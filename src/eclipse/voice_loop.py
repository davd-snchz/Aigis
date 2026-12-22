"""The Voice loop factory: builds the Pipecat pipeline from the configuration.

It is the same factory in production and in the tests (seam 1): only the
transport passed to it and the `type` of each port in the configuration change.

    transport.input()
    → VoiceGate              without the models ready (Asleep, waking…) the voice is dropped
    → VoiceDetector          mode (RTVI client-message); in hands-free, Silero → Turn and voice frames
    → PushToTalkControl      press/release (RTVI client-message) → Turn and voice frames
    → HushControl            hush (RTVI client-message) → Interruption
    → stt
    → user aggregator        writes the user's Turn to the context
    → TurnMerge              merges the user's Turn with the previous one if there was no response
    → ContextTrimming        drops the oldest Turns to fit in the LLM's context
    → llm
    → AssistantState         listening / thinking / speaking / idle → RTVI server-message
    → Announcer              in Idle, says a Delegation notice; Delegation events → RTVI
    → tts
    → transport.output()
    → assistant aggregator   writes what got said (it goes after the output)
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import assert_never

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFinalizedFrame,
    TranscriptionFrame,
    UserStartedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from loguru import logger
from pipecat.audio.turn.base_turn_analyzer import BaseTurnAnalyzer
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADAnalyzer, VADParams
from pipecat.observers.user_bot_latency_observer import LatencyBreakdown, UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi.frames import (
    RTVIClientMessageFrame,
    RTVIServerMessageFrame,
)
from pipecat.services.llm_service import LLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_transport import BaseTransport
from pipecat.turns.user_stop import BaseUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import (
    StrategyMode,
    UserTurnStrategies,
    UserTurnStrategiesParams,
)

from eclipse import config as cfg
from eclipse.adapters import parakeet, qwentts
from eclipse.adapters.fakes import (
    FakeLlm,
    FakeStt,
    FakeTts,
    FakeTurnAnalyzer,
    FakeVad,
)
from eclipse.adapters.llm import LocalLlm
from eclipse.context import ContextTrimming, TurnMerge
from eclipse.delegation import DelegationManager
from eclipse.hands_free import ListeningMode, StopAfterSmartTurn, TurnStart, VoiceDetector
from eclipse.protocol import (
    HUSH,
    PRESS,
    RELEASE,
    Activity,
    cut_message,
    state_message,
)
from eclipse.thresholds import VAD_THRESHOLD, VOICE_END_DELAY_S

INPUT_SAMPLE_RATE = 16000
"""Silero and Parakeet work at 16 kHz."""

OUTPUT_SAMPLE_RATE = 24000
"""qwentts.cpp's."""

OnCrash = Callable[[cfg.ServerPort, str], None]
"""`on_crash(port, reason)`: the server of `port` doesn't answer."""


@dataclass(frozen=True)
class Adapters:
    """The adapters the factory has built, one per port.

    The Voice loop doesn't need them outwards: they are there for seam 1, which
    sets the fakes' script (`type = "fake"`) and observes what they receive.
    """

    stt: STTService
    llm: LLMService
    tts: TTSService
    vad: VADAnalyzer
    """The hands-free one."""
    turn_analyzer: BaseTurnAnalyzer
    """The hands-free one."""


@dataclass
class VoiceLoop:
    """A built Voice loop, ready for `WorkerRunner.add_workers(loop.worker)`."""

    worker: PipelineWorker
    context: LLMContext
    """The conversation's history."""
    adapters: Adapters

    async def send_to_client(self, message: dict) -> None:
        """Sends an RTVI `server-message` to the app (see `protocol`)."""
        await self.worker.rtvi.send_server_message(message)

    async def queue_frame(self, frame: Frame) -> None:
        """Queues a frame at the start of the pipeline, as if it came from the transport."""
        await self.worker.queue_frame(frame)

    async def lose_turn(self) -> None:
        """A model server has crashed: the Turn in progress is lost.

        It is an Interruption: what did not get said is discarded, the history
        keeps only what was said and the Turn doesn't resume when the server comes back.
        """
        await self.worker.rtvi.interrupt_bot()


def build_voice_loop(
    config: cfg.Config,
    transport: BaseTransport,
    *,
    delegations: DelegationManager,
    context: LLMContext | None = None,
    accepts_voice: Callable[[], bool] = lambda: True,
    on_press_without_voice: Callable[[], Awaitable[None]] | None = None,
    on_crash: OnCrash | None = None,
) -> VoiceLoop:
    """Builds the Voice loop over `transport`.

    `accepts_voice` says whether the model servers are ready (the supervisor);
    while they aren't, the audio and press are dropped, and press calls
    `on_press_without_voice` (to Wake). If a port's server doesn't answer in
    time, `on_crash(port, reason)` is called (the supervisor restarts it).

    The `delegations` belong to the process: they outlive the connection. So
    does the `context` (the history), when it is passed: that way the new Active
    device carries on with the same conversation. Without it, the Voice loop
    starts a new one.
    """
    context = context if context is not None else LLMContext()
    mode = ListeningMode()
    def crash(port: cfg.ServerPort) -> Callable[[str], None] | None:
        return (lambda reason: on_crash(port, reason)) if on_crash else None

    stt = _create_stt(config.stt, crash(cfg.ServerPort.STT))
    llm = _create_llm(config.llm, config.system_prompt, crash(cfg.ServerPort.LLM))
    tts = _create_tts(config.tts, crash(cfg.ServerPort.TTS))
    delegations.install(llm, context)
    vad = _create_vad(config.vad)
    turn_analyzer = _create_turn_analyzer(config.turn)
    turn_start = TurnStart(mode)
    user, assistant = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(
                start=[turn_start],
                stop=[
                    StopOnRelease(),
                    StopAfterSmartTurn(mode, turn_analyzer),
                ],
            ),
            # Each Mode has its own stop strategy: the first one to finish decides.
            user_turn_strategies_params=UserTurnStrategiesParams(stop_mode=StrategyMode.FIRST),
            # Pressing and releasing without speaking is not a Turn: neither message nor response.
            empty_user_turn=None,
        ),
    )
    state = AssistantState()

    @assistant.event_handler("on_assistant_turn_stopped")
    async def _assistant_turn_stopped(aggregator, message):
        if message.interrupted:
            text = mark_cut(context) if message.content else ""
            await loop.send_to_client(cut_message(text))
        await turn_start.assistant_turn_ended()

    @user.event_handler("on_user_turn_stopped")
    async def _user_turn_stopped(aggregator, strategy, message):
        await state.user_turn_ended(with_words=bool(message.content))

    latency = UserBotLatencyObserver()

    @latency.event_handler("on_latency_breakdown")
    async def _breakdown(observer, breakdown: LatencyBreakdown):
        logger.info(latency_breakdown(breakdown))

    pipeline = Pipeline(
        [
            transport.input(),
            VoiceGate(accepts_voice, on_press_without_voice),
            VoiceDetector(mode, vad),
            PushToTalkControl(mode),
            HushControl(),
            stt,
            user,
            TurnMerge(),
            ContextTrimming(system_prompt=config.system_prompt, context=config.llm.context),
            llm,
            state,
            delegations.announcer(accepts_voice),
            tts,
            transport.output(),
            assistant,
        ]
    )
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=INPUT_SAMPLE_RATE,
            audio_out_sample_rate=OUTPUT_SAMPLE_RATE,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[latency],
        # By default it cancels the pipeline after 5 minutes of silence; the time
        # without activity is handled by the supervisor (Sleep), not the pipeline.
        idle_timeout_secs=None,
    )
    loop = VoiceLoop(
        worker=worker,
        context=context,
        adapters=Adapters(stt=stt, llm=llm, tts=tts, vad=vad, turn_analyzer=turn_analyzer),
    )
    return loop


CUT_MARK = "—"
"""Closes the assistant's interrupted Turn, so that «sigue» or «¿qué ibas a decir?» work."""


def mark_cut(context: LLMContext) -> str:
    """Adds the cut mark to the assistant's last Turn and returns how it is left.

    The assistant aggregator has already written it with only what got said.
    """
    for message in reversed(context.get_messages()):
        if message.get("role") == "assistant" and isinstance(message.get("content"), str):
            message["content"] = message["content"].rstrip() + CUT_MARK
            return message["content"]
    return ""


def latency_breakdown(breakdown: LatencyBreakdown) -> str:
    """Pipecat's breakdown of a Turn, for the log: which stage each part comes from.

    It is only for diagnosis: the Response latency is measured at the user's ear
    (latency bench), not on the server.
    """
    return "\n".join(["Latencia del Turno:", *breakdown.turn_contribution_lines()])


def _create_stt(stt: cfg.Stt, on_deadline: Callable[[str], None] | None) -> STTService:
    match stt:
        case cfg.Fake():
            return FakeStt()
        case cfg.SttParakeet():
            return parakeet.SttParakeet(url=str(stt.url), on_deadline=on_deadline)
    assert_never(stt)


def _create_llm(
    llm: cfg.Llm, system_prompt: str, on_deadline: Callable[[str], None] | None
) -> LLMService:
    match llm:
        case cfg.Fake():
            return FakeLlm(system_instruction=system_prompt)
        case cfg.LlmOpenai():
            return LocalLlm(
                url=str(llm.url), system_instruction=system_prompt, on_deadline=on_deadline
            )
    assert_never(llm)


def _create_tts(tts: cfg.Tts, on_deadline: Callable[[str], None] | None) -> TTSService:
    match tts:
        case cfg.Fake():
            return FakeTts()
        case cfg.TtsQwentts():
            return qwentts.TtsQwentts(url=str(tts.url), on_deadline=on_deadline)
    assert_never(tts)


def _create_vad(vad: cfg.Vad) -> VADAnalyzer:
    match vad:
        case cfg.Fake():
            return FakeVad()
        case cfg.VadSilero():
            return SileroVADAnalyzer(params=VADParams(confidence=VAD_THRESHOLD))
    assert_never(vad)


def _create_turn_analyzer(turn: cfg.Turn) -> BaseTurnAnalyzer:
    match turn:
        case cfg.Fake():
            return FakeTurnAnalyzer()
        case cfg.TurnSmartTurn():
            # Smart Turn v3.2 on ONNX Runtime, on the CPU: no torch.
            return LocalSmartTurnAnalyzerV3()
    assert_never(turn)


class VoiceGate(FrameProcessor):
    """Drops the user's voice while the assistant can't listen to it.

    Without the models ready no Turn is possible: the mic audio and press don't
    get through. Release does, to close a Turn that started before the gate closed.
    """

    def __init__(
        self,
        accepts_voice: Callable[[], bool],
        on_press_without_voice: Callable[[], Awaitable[None]] | None,
    ):
        super().__init__()
        self._accepts_voice = accepts_voice
        self._on_press_without_voice = on_press_without_voice

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if not self._accepts_voice():
            if isinstance(frame, InputAudioRawFrame):
                return
            if isinstance(frame, RTVIClientMessageFrame) and frame.type == PRESS:
                if self._on_press_without_voice:
                    await self._on_press_without_voice()
                return
        await self.push_frame(frame, direction)


class PushToTalkControl(FrameProcessor):
    """Turns press and release into the start and end of the user's Turn.

    Press opens the Turn (and with it the Interruption) and starts the STT's
    voice segment; release closes the segment, after `VOICE_END_DELAY_S`, and
    proposes the end of the Turn. There is no turn analyzer. In hands-free,
    press does nothing.
    """

    def __init__(self, mode: ListeningMode):
        super().__init__()
        self._mode = mode
        self._pressed = False
        self._releasing = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if isinstance(frame, RTVIClientMessageFrame):
            if frame.type == PRESS:
                await self._press()
            elif frame.type == RELEASE:
                await self._release()

    async def _press(self):
        if self._pressed or self._mode.hands_free:
            return
        if self._releasing:
            # Pressed again before the previous segment closed: close it now.
            await self.cancel_task(self._releasing)
            await self._close_segment()
        self._pressed = True
        await self.push_frame(ProposedUserStartedSpeakingFrame())
        await self.push_frame(VADUserStartedSpeakingFrame())

    async def _release(self):
        if not self._pressed:
            return
        self._pressed = False
        self._releasing = self.create_task(self._close_segment_after_delay())

    async def _close_segment_after_delay(self):
        await asyncio.sleep(VOICE_END_DELAY_S)
        await self._close_segment()

    async def _close_segment(self):
        self._releasing = None
        await self.push_frame(VADUserStoppedSpeakingFrame())
        await self.push_frame(ProposedUserStoppedSpeakingFrame())


class HushControl(FrameProcessor):
    """Hush: the same Interruption as press, but without a user Turn.

    It doesn't go through the turn strategies, so it works the same in both Modes.
    """

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if isinstance(frame, RTVIClientMessageFrame) and frame.type == HUSH:
            await self.broadcast_interruption()


class StopOnRelease(BaseUserTurnStopStrategy):
    """In push-to-talk, the user's Turn ends on release, once it is transcribed.

    It waits for both: the proposed stop (release) and the segment's final
    transcription, whether it has words or not. That way a press and release
    without voice closes the Turn right away, without waiting for the
    `user_turn_stop_timeout` watchdog.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._released = False
        self._transcribed = False

    @property
    def resolves_proposed_turn_stop_frames(self) -> bool:
        return True

    async def handle_user_turn_started(self):
        self._released = self._transcribed = False

    async def process_frame(self, frame: Frame):
        if isinstance(frame, ProposedUserStoppedSpeakingFrame):
            self._released = True
        elif isinstance(frame, TranscriptionFrame) and frame.finalized:
            self._transcribed = True
        elif isinstance(frame, TranscriptionFinalizedFrame):
            self._transcribed = True
        if self._released and self._transcribed:
            self._released = self._transcribed = False
            await self.report_user_turn_stopped()


class AssistantState(FrameProcessor):
    """Tells the client what the assistant is doing: listening, thinking, speaking or idle.

    It sits between the LLM and the TTS: it sees the user's Turns and the LLM's
    responses go down, and the assistant's speech come up from the output. It
    only reports changes.

    The end of the user's Turn is not taken from `UserStoppedSpeakingFrame`:
    that frame doesn't say whether the Turn had words (and there will be a
    response) or was empty, and it arrives before the LLM's response, so the
    state would go through «idle» before «thinking». The user aggregator
    reports it with `user_turn_ended`.
    """

    def __init__(self):
        super().__init__()
        self._user_speaking = False
        self._thinking = False
        self._response_with_text = False
        self._assistant_speaking = False
        self._state = Activity.IDLE

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        match frame:
            case UserStartedSpeakingFrame():
                self._user_speaking = True
            case LLMFullResponseStartFrame():
                self._thinking, self._response_with_text = True, False
            case LLMTextFrame():
                self._response_with_text = True
            case LLMFullResponseEndFrame() if not self._response_with_text:
                self._thinking = False
            case InterruptionFrame():
                self._thinking = False
            case BotStartedSpeakingFrame():
                self._thinking, self._assistant_speaking = False, True
            case BotStoppedSpeakingFrame():
                self._assistant_speaking = False
            case _:
                return
        await self._report()

    async def user_turn_ended(self, with_words: bool):
        self._user_speaking = False
        if with_words:
            self._thinking = True
        await self._report()

    async def _report(self):
        if self._user_speaking:
            state = Activity.LISTENING
        elif self._assistant_speaking:
            state = Activity.SPEAKING
        elif self._thinking:
            state = Activity.THINKING
        else:
            state = Activity.IDLE
        if state != self._state:
            self._state = state
            await self.push_frame(RTVIServerMessageFrame(data=state_message(state)))
