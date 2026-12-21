"""Modo de escucha del Bucle de voz: push-to-talk o manos libres.

El cliente cambia de Modo con el `client-message` RTVI `modo`, sin reconectar.
En manos libres deciden dos detectores, en la CPU del servidor y con ONNX
Runtime (sin torch): Silero, el inicio y el fin de la voz, y Smart Turn v3.2,
el fin del Turno, que espera si la pausa llega a mitad de frase.
En push-to-talk los dos están parados: el Turno lo marcan pulsar y soltar.
"""

from pipecat.audio.turn.base_turn_analyzer import BaseTurnAnalyzer
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADAnalyzer
from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    ProposedUserStartedSpeakingFrame,
)
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.processors.frame_processor import FrameDirection
from pipecat.processors.frameworks.rtvi.frames import RTVIClientMessageFrame
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy

MODO = "modo"
"""Tipo del `client-message` RTVI con el Modo: `{"modo": "push_to_talk" | "manos_libres"}`."""

PUSH_TO_TALK = "push_to_talk"
MANOS_LIBRES = "manos_libres"


class ModoDeEscucha:
    """El Modo vigente, compartido por las piezas del Bucle de voz que dependen de él."""

    def __init__(self):
        self.actual = PUSH_TO_TALK

    @property
    def manos_libres(self) -> bool:
        return self.actual == MANOS_LIBRES


def crear_vad() -> VADAnalyzer:
    return SileroVADAnalyzer()


def crear_detector_de_turno() -> BaseTurnAnalyzer:
    return LocalSmartTurnAnalyzerV3()


class DetectorDeVoz(VADProcessor):
    """Atiende el cambio de Modo y, en manos libres, detecta la voz del usuario.

    Al empezar la voz propone el inicio del Turno, como pulsar en push-to-talk
    (y con él llega la Interrupción); el inicio y el fin de la voz delimitan
    además los segmentos que transcribe el STT. En push-to-talk el audio pasa
    sin analizarlo.
    """

    def __init__(self, modo: ModoDeEscucha, vad: VADAnalyzer):
        super().__init__(vad_analyzer=vad)
        self._modo = modo

        @self._vad_controller.event_handler("on_speech_started")
        async def _proponer_turno(_controlador):
            await self.push_frame(ProposedUserStartedSpeakingFrame())

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, RTVIClientMessageFrame) and frame.type == MODO:
            modo = (frame.data or {}).get("modo")
            if modo in (PUSH_TO_TALK, MANOS_LIBRES):
                self._modo.actual = modo
        if isinstance(frame, InputAudioRawFrame) and not self._modo.manos_libres:
            # Sin analizar: lo de FrameProcessor.process_frame y pasarlo.
            await super(VADProcessor, self).process_frame(frame, direction)
            await self.push_frame(frame, direction)
            return
        await super().process_frame(frame, direction)


class FinTrasSmartTurn(TurnAnalyzerUserTurnStopStrategy):
    """En manos libres, el Turno acaba cuando Smart Turn da la frase por terminada.

    Una pausa que juzga a mitad de frase no cierra el Turno; tras
    `SmartTurnParams.stop_secs` de silencio, sí. En push-to-talk no mira nada.
    """

    def __init__(self, modo: ModoDeEscucha, detector_de_turno: BaseTurnAnalyzer):
        super().__init__(turn_analyzer=detector_de_turno)
        self._modo = modo

    @property
    def requires_vad(self) -> bool:
        # La voz la detecta `DetectorDeVoz`, antes del STT: el agregador del
        # usuario no debe poner su Silero por defecto.
        return False

    async def process_frame(self, frame: Frame):
        if not self._modo.manos_libres:
            return None
        return await super().process_frame(frame)
