"""The Voice loop's Listening mode: push-to-talk or hands-free.

The client switches Mode with the RTVI `client-message` `modo`, without
reconnecting. In hands-free two analyzers decide, on the server's CPU and with
ONNX Runtime (no torch): Silero, the start and end of the voice, and Smart
Turn v3.2, the end of the Turn, which waits if the pause comes mid-sentence.
In push-to-talk both are stopped: press and release mark the Turn.
"""

import asyncio

from loguru import logger
from pipecat.audio.turn.base_turn_analyzer import BaseTurnAnalyzer
from pipecat.audio.vad.vad_analyzer import VADAnalyzer
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    ProposedUserStartedSpeakingFrame,
    TranscriptionFinalizedFrame,
    TranscriptionFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.processors.frame_processor import FrameDirection
from pipecat.processors.frameworks.rtvi.frames import (
    RTVIClientMessageFrame,
    RTVIServerMessageFrame,
)
from pipecat.turns.user_start import BaseUserTurnStartStrategy
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy

from pipecat.utils.text.word_count import count_spoken_words

from eclipse.protocol import (
    HANDS_FREE,
    MODE,
    PUSH_TO_TALK,
    possible_interruption_message,
    restore_volume_message,
)
from eclipse.thresholds import (
    CONTINUOUS_VOICE_TO_CONFIRM_INTERRUPTION_S,
    FALSE_INTERRUPTION_GAIN,
    INTERRUPTED_TURN_WAIT_S,
    WORDS_TO_CONFIRM_INTERRUPTION,
)

class ListeningMode:
    """The current Mode, shared by the Voice loop pieces that depend on it."""

    def __init__(self):
        self.current = PUSH_TO_TALK

    @property
    def hands_free(self) -> bool:
        return self.current == HANDS_FREE


class VoiceDetector(VADProcessor):
    """Handles the Mode switch and, in hands-free, detects the user's voice.

    When the voice starts it proposes the start of the Turn, like pressing in
    push-to-talk (`TurnStart` decides whether it interrupts right away or is a
    possible Interruption); the start and end of the voice also delimit the
    segments the STT transcribes. In push-to-talk the audio goes through
    without being analysed.
    """

    def __init__(self, mode: ListeningMode, vad: VADAnalyzer):
        super().__init__(vad_analyzer=vad)
        self._mode = mode

        @self._vad_controller.event_handler("on_speech_started")
        async def _propose_turn(_controller):
            await self.push_frame(ProposedUserStartedSpeakingFrame())

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, RTVIClientMessageFrame) and frame.type == MODE:
            mode = (frame.data or {}).get("modo")
            if mode in (PUSH_TO_TALK, HANDS_FREE):
                self._mode.current = mode
        if isinstance(frame, InputAudioRawFrame) and not self._mode.hands_free:
            # Unanalysed: what FrameProcessor.process_frame does, and pass it on.
            await super(VADProcessor, self).process_frame(frame, direction)
            await self.push_frame(frame, direction)
            return
        await super().process_frame(frame, direction)


class StopAfterSmartTurn(TurnAnalyzerUserTurnStopStrategy):
    """In hands-free, the Turn ends when Smart Turn judges the sentence finished.

    A pause it judges mid-sentence doesn't close the Turn; after
    `SmartTurnParams.stop_secs` of silence, it does. A Turn whose segments have
    had no words closes as soon as the STT confirms it. In push-to-talk it
    looks at nothing.
    """

    def __init__(self, mode: ListeningMode, turn_analyzer: BaseTurnAnalyzer):
        super().__init__(turn_analyzer=turn_analyzer)
        self._mode = mode
        self._with_words = False

    @property
    def requires_vad(self) -> bool:
        # The voice is detected by `VoiceDetector`, before the STT: the user
        # aggregator must not put in its default Silero.
        return False

    async def handle_user_turn_started(self):
        self._with_words = False
        # An Interruption confirmed by the STT's words opens the Turn when the
        # segment has already ended: what Smart Turn concluded from it still
        # holds to close the Turn.
        if self._vad_user_speaking or not self._vad_stopped:
            await super().handle_user_turn_started()

    async def process_frame(self, frame: Frame):
        if not self._mode.hands_free:
            return None
        await super().process_frame(frame)
        if isinstance(frame, TranscriptionFrame) and frame.text.strip():
            self._with_words = True
        elif isinstance(frame, TranscriptionFinalizedFrame) and not self._with_words:
            # There was only a cough, a noise or an echo: the Turn closes now,
            # empty and without a response, instead of waiting for `user_turn_stop_timeout`.
            if not self._vad_user_speaking:
                await self.report_user_turn_stopped()
        return None


class TurnStart(BaseUserTurnStartStrategy):
    """Opens the user's Turn proposed by pressing or by the voice, with the Interruption.

    In hands-free, if the assistant is speaking, the voice doesn't interrupt it
    on the spot: it may be a cough, a noise or an echo (False interruption). The
    client is told about the possible Interruption, so it lowers the voice, and
    it is decided afterwards: an STT word or a stretch of continuous voice
    confirms it. If the segment ends without words, the client is told to
    restore the volume.

    If the assistant finishes speaking while it is being decided, its Turn stays
    whole and what was said with words is a normal Turn, without an Interruption.
    """

    def __init__(self, mode: ListeningMode):
        super().__init__()
        self._mode = mode
        self._assistant_speaking = False
        self._deciding = False
        self._volume_lowered = False
        self._voice_limit: asyncio.Task | None = None
        self._assistant_written = asyncio.Event()

    @property
    def resolves_proposed_turn_start_frames(self) -> bool:
        return True

    async def process_frame(self, frame: Frame):
        match frame:
            case BotStartedSpeakingFrame():
                self._assistant_speaking = True
            case BotStoppedSpeakingFrame():
                self._assistant_speaking = False
                if self._deciding:
                    await self._assistant_done_while_deciding()
            case ProposedUserStartedSpeakingFrame():
                await self._voice_started()
            case VADUserStoppedSpeakingFrame():
                await self._stop_voice_limit()
            case TranscriptionFrame() if self._deciding:
                if count_spoken_words(frame.text) >= WORDS_TO_CONFIRM_INTERRUPTION:
                    await self._confirm_after_the_segment()
                else:
                    await self._discard_if_no_longer_speaking()
            case TranscriptionFinalizedFrame() if self._deciding:
                await self._discard_if_no_longer_speaking()

    async def handle_user_turn_started(self):
        # With the Interruption, the client restores the volume on its own.
        self._deciding = self._volume_lowered = False
        await self._stop_voice_limit()

    async def cleanup(self):
        await super().cleanup()
        await self._stop_voice_limit()

    async def assistant_turn_ended(self):
        """The assistant aggregator has written its Turn to the history."""
        self._assistant_written.set()

    async def _voice_started(self):
        if not (self._mode.hands_free and self._assistant_speaking):
            await self.report_user_turn_started()
            return
        if not self._deciding:
            self._deciding = True
            await self._lower_volume()
        await self._stop_voice_limit()
        self._voice_limit = self.create_task(self._confirm_at_the_voice_limit(), "voice_limit")

    async def _assistant_done_while_deciding(self):
        await self._restore_volume()
        if self._voice_limit:
            # The user is still speaking: it is their Turn now.
            await self._open_turn()

    async def _discard_if_no_longer_speaking(self):
        """The segment had no words: if the voice doesn't go on, the Interruption was false."""
        if self._voice_limit:
            return
        self._deciding = False
        # In case the STT gave something without words (punctuation): it belongs to no Turn.
        await self.trigger_reset_aggregation()
        await self._restore_volume()

    async def _confirm_at_the_voice_limit(self):
        await asyncio.sleep(CONTINUOUS_VOICE_TO_CONFIRM_INTERRUPTION_S)
        self._voice_limit = None
        await self._open_turn()

    async def _stop_voice_limit(self):
        task, self._voice_limit = self._voice_limit, None
        if task and task is not asyncio.current_task():
            await self.cancel_task(task)

    async def _confirm_after_the_segment(self):
        """Opens the user's Turn with the segment already transcribed.

        That Turn may close right away: if it interrupts the assistant, it first
        has to wait for the interrupted Turn to be written, or the user's would
        reach the history first.
        """
        interrupts = self._assistant_speaking
        self._assistant_written.clear()
        await self._open_turn()
        if not interrupts:
            return
        try:
            await asyncio.wait_for(self._assistant_written.wait(), INTERRUPTED_TURN_WAIT_S)
        except TimeoutError:
            logger.warning("El Turno interrumpido del asistente no se cerró a tiempo")

    async def _open_turn(self):
        """Opens the user's Turn; interrupts the assistant if it is still speaking."""
        await self.report_user_turn_started(enable_interruptions=self._assistant_speaking)

    async def _lower_volume(self):
        self._volume_lowered = True
        await self.push_frame(RTVIServerMessageFrame(data=possible_interruption_message(FALSE_INTERRUPTION_GAIN)))

    async def _restore_volume(self):
        if self._volume_lowered:
            self._volume_lowered = False
            await self.push_frame(RTVIServerMessageFrame(data=restore_volume_message()))
