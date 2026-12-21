"""Modo de escucha del Bucle de voz: push-to-talk o manos libres.

El cliente cambia de Modo con el `client-message` RTVI `modo`, sin reconectar.
En manos libres deciden dos detectores, en la CPU del servidor y con ONNX
Runtime (sin torch): Silero, el inicio y el fin de la voz, y Smart Turn v3.2,
el fin del Turno, que espera si la pausa llega a mitad de frase.
En push-to-talk los dos están parados: el Turno lo marcan pulsar y soltar.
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
    TranscriptionFrame,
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

from aigis.umbrales import GANANCIA_INTERRUPCION_FALSA, PALABRAS_PARA_CONFIRMAR_INTERRUPCION

MODO = "modo"
"""Tipo del `client-message` RTVI con el Modo: `{"modo": "push_to_talk" | "manos_libres"}`."""

ESPERA_AL_TURNO_INTERRUMPIDO_S = 0.5
"""Lo más que se espera a que el Turno interrumpido del asistente quede en el historial."""

PUSH_TO_TALK = "push_to_talk"
MANOS_LIBRES = "manos_libres"


class ModoDeEscucha:
    """El Modo vigente, compartido por las piezas del Bucle de voz que dependen de él."""

    def __init__(self):
        self.actual = PUSH_TO_TALK

    @property
    def manos_libres(self) -> bool:
        return self.actual == MANOS_LIBRES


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

    async def handle_user_turn_started(self):
        # Una Interrupción confirmada por las palabras del STT abre el Turno
        # cuando el segmento ya ha terminado: lo que Smart Turn concluyó de él
        # sigue valiendo para cerrar el Turno.
        if self._vad_user_speaking or not self._vad_stopped:
            await super().handle_user_turn_started()

    async def process_frame(self, frame: Frame):
        if not self._modo.manos_libres:
            return None
        return await super().process_frame(frame)


def mensaje_de_posible_interrupcion() -> dict:
    """El `server-message` RTVI que pide al cliente bajar la voz mientras se decide."""
    return {"tipo": "posible_interrupcion", "ganancia": GANANCIA_INTERRUPCION_FALSA}


class InicioDelTurno(BaseUserTurnStartStrategy):
    """Abre el Turno del usuario propuesto por pulsar o por la voz, con la Interrupción.

    En manos libres, si el asistente está hablando, la voz no lo interrumpe en el
    acto: puede ser una tos, un ruido o un eco (Interrupción falsa). Se avisa al
    cliente de la posible Interrupción, para que baje la voz, y se decide después.
    """

    def __init__(self, modo: ModoDeEscucha):
        super().__init__()
        self._modo = modo
        self._asistente_habla = False
        self._decidiendo = False
        self._asistente_cerrado = asyncio.Event()

    @property
    def resolves_proposed_turn_start_frames(self) -> bool:
        return True

    async def process_frame(self, frame: Frame):
        match frame:
            case BotStartedSpeakingFrame():
                self._asistente_habla = True
            case BotStoppedSpeakingFrame():
                self._asistente_habla = False
            case ProposedUserStartedSpeakingFrame():
                if self._decidiendo:
                    return
                if self._modo.manos_libres and self._asistente_habla:
                    self._decidiendo = True
                    await self.push_frame(
                        RTVIServerMessageFrame(data=mensaje_de_posible_interrupcion())
                    )
                else:
                    await self.report_user_turn_started()
            case TranscriptionFrame() if self._decidiendo:
                if count_spoken_words(frame.text) >= PALABRAS_PARA_CONFIRMAR_INTERRUPCION:
                    await self._confirmar()

    async def handle_user_turn_started(self):
        self._decidiendo = False

    async def fin_del_turno_del_asistente(self):
        """El agregador del asistente ha escrito su Turno en el historial."""
        self._asistente_cerrado.set()

    async def _confirmar(self):
        """Hace la Interrupción y abre el Turno del usuario.

        Si el segmento ya está transcrito, el Turno del usuario puede cerrarse
        enseguida: antes hay que esperar a que el Turno interrumpido del
        asistente quede escrito, o el del usuario llegaría antes al historial.
        """
        self._decidiendo = False
        self._asistente_cerrado.clear()
        await self.report_user_turn_started()
        try:
            await asyncio.wait_for(self._asistente_cerrado.wait(), ESPERA_AL_TURNO_INTERRUMPIDO_S)
        except TimeoutError:
            logger.warning("El Turno interrumpido del asistente no se cerró a tiempo")
