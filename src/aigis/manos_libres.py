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

from aigis.umbrales import (
    GANANCIA_INTERRUPCION_FALSA,
    PALABRAS_PARA_CONFIRMAR_INTERRUPCION,
    VOZ_CONTINUA_PARA_CONFIRMAR_INTERRUPCION_S,
)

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
    (`InicioDelTurno` decide si interrumpe ya o es una posible Interrupción); el
    inicio y el fin de la voz delimitan además los segmentos que transcribe el
    STT. En push-to-talk el audio pasa sin analizarlo.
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
    `SmartTurnParams.stop_secs` de silencio, sí. Un Turno cuyos segmentos no han
    tenido palabras se cierra en cuanto el STT lo confirma. En push-to-talk no
    mira nada.
    """

    def __init__(self, modo: ModoDeEscucha, detector_de_turno: BaseTurnAnalyzer):
        super().__init__(turn_analyzer=detector_de_turno)
        self._modo = modo
        self._con_palabras = False

    @property
    def requires_vad(self) -> bool:
        # La voz la detecta `DetectorDeVoz`, antes del STT: el agregador del
        # usuario no debe poner su Silero por defecto.
        return False

    async def handle_user_turn_started(self):
        self._con_palabras = False
        # Una Interrupción confirmada por las palabras del STT abre el Turno
        # cuando el segmento ya ha terminado: lo que Smart Turn concluyó de él
        # sigue valiendo para cerrar el Turno.
        if self._vad_user_speaking or not self._vad_stopped:
            await super().handle_user_turn_started()

    async def process_frame(self, frame: Frame):
        if not self._modo.manos_libres:
            return None
        await super().process_frame(frame)
        if isinstance(frame, TranscriptionFrame) and frame.text.strip():
            self._con_palabras = True
        elif isinstance(frame, TranscriptionFinalizedFrame) and not self._con_palabras:
            # Solo ha habido una tos, un ruido o un eco: el Turno se cierra ya,
            # vacío y sin respuesta, en lugar de esperar a `user_turn_stop_timeout`.
            if not self._vad_user_speaking:
                await self.report_user_turn_stopped()
        return None


def mensaje_de_posible_interrupcion() -> dict:
    """El `server-message` RTVI que pide al cliente bajar la voz mientras se decide."""
    return {"tipo": "posible_interrupcion", "ganancia": GANANCIA_INTERRUPCION_FALSA}


MENSAJE_DE_RECUPERAR_VOLUMEN = {"tipo": "recuperar_volumen"}
"""El `server-message` RTVI que devuelve la voz del asistente a su volumen.

La Interrupción era falsa, o el asistente ha acabado de hablar mientras se decidía.
"""


class InicioDelTurno(BaseUserTurnStartStrategy):
    """Abre el Turno del usuario propuesto por pulsar o por la voz, con la Interrupción.

    En manos libres, si el asistente está hablando, la voz no lo interrumpe en el
    acto: puede ser una tos, un ruido o un eco (Interrupción falsa). Se avisa al
    cliente de la posible Interrupción, para que baje la voz, y se decide después:
    la confirman una palabra del STT o un rato de voz continua. Si el segmento
    acaba sin palabras, se avisa al cliente de que recupere el volumen.

    Si el asistente acaba de hablar mientras se decide, su Turno queda entero y
    lo dicho con palabras es un Turno normal, sin Interrupción.
    """

    def __init__(self, modo: ModoDeEscucha):
        super().__init__()
        self._modo = modo
        self._asistente_habla = False
        self._decidiendo = False
        self._volumen_bajo = False
        self._tope_de_voz: asyncio.Task | None = None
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
                if self._decidiendo:
                    await self._asistente_acabado_mientras_se_decide()
            case ProposedUserStartedSpeakingFrame():
                await self._voz_empezada()
            case VADUserStoppedSpeakingFrame():
                await self._parar_tope_de_voz()
            case TranscriptionFrame() if self._decidiendo:
                if count_spoken_words(frame.text) >= PALABRAS_PARA_CONFIRMAR_INTERRUPCION:
                    await self._confirmar_tras_el_segmento()
                else:
                    await self._descartar_si_ya_no_habla()
            case TranscriptionFinalizedFrame() if self._decidiendo:
                await self._descartar_si_ya_no_habla()

    async def handle_user_turn_started(self):
        # Con la Interrupción, el cliente recupera el volumen por su cuenta.
        self._decidiendo = self._volumen_bajo = False
        await self._parar_tope_de_voz()

    async def cleanup(self):
        await super().cleanup()
        await self._parar_tope_de_voz()

    async def fin_del_turno_del_asistente(self):
        """El agregador del asistente ha escrito su Turno en el historial."""
        self._asistente_cerrado.set()

    async def _voz_empezada(self):
        if not (self._modo.manos_libres and self._asistente_habla):
            await self.report_user_turn_started()
            return
        if not self._decidiendo:
            self._decidiendo = True
            await self._bajar_volumen()
        await self._parar_tope_de_voz()
        self._tope_de_voz = self.create_task(self._confirmar_al_tope_de_voz(), "tope_de_voz")

    async def _asistente_acabado_mientras_se_decide(self):
        await self._recuperar_volumen()
        if self._tope_de_voz:
            # El usuario sigue hablando: ya es su Turno.
            await self._abrir_turno()

    async def _descartar_si_ya_no_habla(self):
        """El segmento no tenía palabras: si no sigue la voz, la Interrupción era falsa."""
        if self._tope_de_voz:
            return
        self._decidiendo = False
        # Por si el STT dio algo sin palabras (puntuación): no es de ningún Turno.
        await self.trigger_reset_aggregation()
        await self._recuperar_volumen()

    async def _confirmar_al_tope_de_voz(self):
        await asyncio.sleep(VOZ_CONTINUA_PARA_CONFIRMAR_INTERRUPCION_S)
        self._tope_de_voz = None
        await self._abrir_turno()

    async def _parar_tope_de_voz(self):
        tarea, self._tope_de_voz = self._tope_de_voz, None
        if tarea and tarea is not asyncio.current_task():
            await self.cancel_task(tarea)

    async def _confirmar_tras_el_segmento(self):
        """Abre el Turno del usuario con el segmento ya transcrito.

        Ese Turno puede cerrarse enseguida: si interrumpe al asistente, antes hay
        que esperar a que el Turno interrumpido quede escrito, o el del usuario
        llegaría antes al historial.
        """
        interrumpe = self._asistente_habla
        self._asistente_cerrado.clear()
        await self._abrir_turno()
        if not interrumpe:
            return
        try:
            await asyncio.wait_for(self._asistente_cerrado.wait(), ESPERA_AL_TURNO_INTERRUMPIDO_S)
        except TimeoutError:
            logger.warning("El Turno interrumpido del asistente no se cerró a tiempo")

    async def _abrir_turno(self):
        """Abre el Turno del usuario; interrumpe al asistente si aún habla."""
        await self.report_user_turn_started(enable_interruptions=self._asistente_habla)

    async def _bajar_volumen(self):
        self._volumen_bajo = True
        await self.push_frame(RTVIServerMessageFrame(data=mensaje_de_posible_interrupcion()))

    async def _recuperar_volumen(self):
        if self._volumen_bajo:
            self._volumen_bajo = False
            await self.push_frame(RTVIServerMessageFrame(data=MENSAJE_DE_RECUPERAR_VOLUMEN))
