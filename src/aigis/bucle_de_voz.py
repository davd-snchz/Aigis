"""Fábrica del Bucle de voz: monta la pipeline de Pipecat desde la configuración.

Es la misma fábrica en producción y en los tests (costura 1): solo cambia el
transporte que se le pasa y el `tipo` de cada puerto en la configuración.

    transporte.input()
    → PuertaDeVoz            sin modelos listos (Dormido, despertando…) se descarta la voz
    → DetectorDeVoz          modo (client-message RTVI); en manos libres, Silero → frames de Turno y de voz
    → ControlPushToTalk      pulsar/soltar (client-message RTVI) → frames de Turno y de voz
    → ControlCallar          callar (client-message RTVI) → Interrupción
    → stt
    → agregador del usuario  escribe el Turno del usuario en el contexto
    → UnionDeTurnos          funde el Turno del usuario con el anterior si no hubo respuesta
    → RecorteDelContexto     descarta los Turnos más antiguos para caber en el contexto del LLM
    → llm
    → EstadoDelAsistente     escuchando / pensando / hablando / reposo → server-message RTVI
    → Anunciador             en Reposo, dice un aviso de Delegación; eventos de Delegación → RTVI
    → tts
    → transporte.output()
    → agregador del asistente  escribe lo que llegó a decirse (va detrás de la salida)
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

from aigis import configuracion as cfg
from aigis.adaptadores import parakeet, qwentts
from aigis.adaptadores.falsos import (
    DetectorDeTurnoFalso,
    LlmFalso,
    SttFalso,
    TtsFalso,
    VadFalso,
)
from aigis.adaptadores.llm import LlmLocal
from aigis.contexto import RecorteDelContexto, UnionDeTurnos
from aigis.delegacion import GestorDeDelegaciones
from aigis.manos_libres import DetectorDeVoz, FinTrasSmartTurn, InicioDelTurno, ModoDeEscucha
from aigis.umbrales import UMBRAL_VAD

FRECUENCIA_ENTRADA = 16000
"""Silero y Parakeet trabajan a 16 kHz."""

FRECUENCIA_SALIDA = 24000
"""La de qwentts.cpp."""

RETRASO_FIN_DE_VOZ_S = 0.15
"""Cuánto se retrasa el fin del segmento de voz tras soltar.

El «soltar» llega por el data channel antes que el último audio por RTP (y, en
Pipecat, el audio cruza una cola que los frames de sistema se saltan): sin este
margen, el final de lo dicho se quedaría fuera del segmento que transcribe el STT.
"""

PULSAR = "pulsar"
SOLTAR = "soltar"
"""Tipos de los `client-message` RTVI de push-to-talk."""

CALLAR = "callar"
"""Tipo del `client-message` RTVI del control para callar (la barra y Esc)."""


AlCaer = Callable[[str, str], None]
"""`al_caer(puerto, motivo)`: el servidor de `puerto` ("llm", "stt" o "tts") no contesta."""


@dataclass
class BucleDeVoz:
    """Un Bucle de voz montado, listo para `WorkerRunner.add_workers(bucle.worker)`."""

    worker: PipelineWorker
    contexto: LLMContext
    """El historial de la conversación."""
    stt: STTService
    llm: LLMService
    tts: TTSService
    vad: VADAnalyzer
    """El de manos libres."""
    detector_de_turno: BaseTurnAnalyzer
    """El de manos libres."""

    async def perder_turno(self) -> None:
        """Se ha caído un servidor de modelos: el Turno en curso se pierde.

        Es una Interrupción: se descarta lo que no llegó a decirse, el historial
        guarda solo lo dicho y el Turno no se reanuda al volver el servidor.
        """
        await self.worker.rtvi.interrupt_bot()


def montar_bucle_de_voz(
    configuracion: cfg.Configuracion,
    transporte: BaseTransport,
    *,
    delegaciones: GestorDeDelegaciones,
    contexto: LLMContext | None = None,
    acepta_voz: Callable[[], bool] = lambda: True,
    al_pulsar_sin_voz: Callable[[], Awaitable[None]] | None = None,
    al_caer: AlCaer | None = None,
) -> BucleDeVoz:
    """Monta el Bucle de voz sobre `transporte`.

    `acepta_voz` dice si los servidores de modelos están listos (el supervisor);
    mientras no lo estén, se descartan el audio y pulsar, y pulsar llama a
    `al_pulsar_sin_voz` (para Despertar). Si el servidor de un puerto no contesta
    a tiempo, se llama a `al_caer(puerto, motivo)` (el supervisor lo reinicia).

    Las `delegaciones` son del proceso: sobreviven a la conexión. El `contexto`
    (el historial) también, cuando se pasa: así el Dispositivo activo nuevo
    sigue la misma conversación. Sin él, el Bucle de voz empieza una nueva.
    """
    contexto = contexto if contexto is not None else LLMContext()
    modo = ModoDeEscucha()
    def caida(puerto: str) -> Callable[[str], None] | None:
        return (lambda motivo: al_caer(puerto, motivo)) if al_caer else None

    stt = _crear_stt(configuracion.stt, caida("stt"))
    llm = _crear_llm(configuracion.llm, configuracion.system_prompt, caida("llm"))
    tts = _crear_tts(configuracion.tts, caida("tts"))
    delegaciones.instalar(llm, contexto)
    vad = _crear_vad(configuracion.vad)
    detector_de_turno = _crear_detector_de_turno(configuracion.turno)
    inicio = InicioDelTurno(modo)
    usuario, asistente = LLMContextAggregatorPair(
        contexto,
        user_params=LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(
                start=[inicio],
                stop=[
                    FinAlSoltar(),
                    FinTrasSmartTurn(modo, detector_de_turno),
                ],
            ),
            # Cada Modo tiene su estrategia de fin: decide la primera que acaba.
            user_turn_strategies_params=UserTurnStrategiesParams(stop_mode=StrategyMode.FIRST),
            # Pulsar y soltar sin hablar no es un Turno: ni mensaje ni respuesta.
            empty_user_turn=None,
        ),
    )
    estado = EstadoDelAsistente()

    @asistente.event_handler("on_assistant_turn_stopped")
    async def _fin_del_turno_del_asistente(agregador, mensaje):
        if mensaje.interrupted:
            texto = marcar_corte(contexto) if mensaje.content else ""
            await worker.rtvi.send_server_message(mensaje_de_corte(texto))
        await inicio.fin_del_turno_del_asistente()

    @usuario.event_handler("on_user_turn_stopped")
    async def _fin_del_turno(agregador, estrategia, mensaje):
        await estado.fin_del_turno_del_usuario(con_palabras=bool(mensaje.content))

    latencia = UserBotLatencyObserver()

    @latencia.event_handler("on_latency_breakdown")
    async def _desglose(observador, desglose: LatencyBreakdown):
        logger.info(desglose_de_latencia(desglose))

    pipeline = Pipeline(
        [
            transporte.input(),
            PuertaDeVoz(acepta_voz, al_pulsar_sin_voz),
            DetectorDeVoz(modo, vad),
            ControlPushToTalk(modo),
            ControlCallar(),
            stt,
            usuario,
            UnionDeTurnos(),
            RecorteDelContexto(
                system_prompt=configuracion.system_prompt, contexto=configuracion.llm.contexto
            ),
            llm,
            estado,
            delegaciones.anunciador(acepta_voz),
            tts,
            transporte.output(),
            asistente,
        ]
    )
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=FRECUENCIA_ENTRADA,
            audio_out_sample_rate=FRECUENCIA_SALIDA,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[latencia],
        # Por defecto cancela la pipeline tras 5 minutos de silencio; el tiempo
        # sin actividad lo gestiona el supervisor (Dormir), no la pipeline.
        idle_timeout_secs=None,
    )
    return BucleDeVoz(
        worker=worker,
        contexto=contexto,
        stt=stt,
        llm=llm,
        tts=tts,
        vad=vad,
        detector_de_turno=detector_de_turno,
    )


MARCA_DE_CORTE = "—"
"""Cierra el Turno del asistente interrumpido, para que «sigue» o «¿qué ibas a decir?» funcionen."""


def marcar_corte(contexto: LLMContext) -> str:
    """Añade la marca de corte al último Turno del asistente y devuelve cómo queda.

    El agregador del asistente ya lo ha escrito con solo lo que llegó a decirse.
    """
    for mensaje in reversed(contexto.get_messages()):
        if mensaje.get("role") == "assistant" and isinstance(mensaje.get("content"), str):
            mensaje["content"] = mensaje["content"].rstrip() + MARCA_DE_CORTE
            return mensaje["content"]
    return ""


def mensaje_de_corte(texto: str) -> dict:
    """El `server-message` RTVI con el Turno del asistente interrumpido, tal como queda.

    La app muestra las frases según se generan; al cortar, las sustituye por lo
    que llegó a decirse. Vacío si no llegó a decir nada: la respuesta no deja rastro.
    """
    return {"tipo": "corte", "texto": texto}


def desglose_de_latencia(desglose: LatencyBreakdown) -> str:
    """El desglose de Pipecat de un Turno, para el log: de qué etapa sale cada parte.

    Es solo para diagnosticar: la Latencia de respuesta se mide en el oído del
    usuario (banco de latencia), no en el servidor.
    """
    return "\n".join(["Latencia del Turno:", *desglose.turn_contribution_lines()])


def _crear_stt(stt: cfg.Stt, al_agotar_plazo: Callable[[str], None] | None) -> STTService:
    match stt:
        case cfg.Falso():
            return SttFalso()
        case cfg.SttParakeet():
            return parakeet.SttParakeet(url=str(stt.url), al_agotar_plazo=al_agotar_plazo)
    assert_never(stt)


def _crear_llm(
    llm: cfg.Llm, system_prompt: str, al_agotar_plazo: Callable[[str], None] | None
) -> LLMService:
    match llm:
        case cfg.Falso():
            return LlmFalso(system_instruction=system_prompt)
        case cfg.LlmOpenai():
            return LlmLocal(
                url=str(llm.url), system_instruction=system_prompt, al_agotar_plazo=al_agotar_plazo
            )
    assert_never(llm)


def _crear_tts(tts: cfg.Tts, al_agotar_plazo: Callable[[str], None] | None) -> TTSService:
    match tts:
        case cfg.Falso():
            return TtsFalso()
        case cfg.TtsQwentts():
            return qwentts.TtsQwentts(url=str(tts.url), al_agotar_plazo=al_agotar_plazo)
    assert_never(tts)


def _crear_vad(vad: cfg.Vad) -> VADAnalyzer:
    match vad:
        case cfg.Falso():
            return VadFalso()
        case cfg.VadSilero():
            return SileroVADAnalyzer(params=VADParams(confidence=UMBRAL_VAD))
    assert_never(vad)


def _crear_detector_de_turno(turno: cfg.Turno) -> BaseTurnAnalyzer:
    match turno:
        case cfg.Falso():
            return DetectorDeTurnoFalso()
        case cfg.TurnoSmartTurn():
            # Smart Turn v3.2 en ONNX Runtime, en la CPU: sin torch.
            return LocalSmartTurnAnalyzerV3()
    assert_never(turno)


class PuertaDeVoz(FrameProcessor):
    """Descarta la voz del usuario mientras el asistente no puede escucharla.

    Sin los modelos listos no hay Turno posible: el audio del micro y pulsar no
    pasan. Soltar sí, para cerrar un Turno que empezó antes de cerrarse la puerta.
    """

    def __init__(
        self,
        acepta_voz: Callable[[], bool],
        al_pulsar_sin_voz: Callable[[], Awaitable[None]] | None,
    ):
        super().__init__()
        self._acepta_voz = acepta_voz
        self._al_pulsar_sin_voz = al_pulsar_sin_voz

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if not self._acepta_voz():
            if isinstance(frame, InputAudioRawFrame):
                return
            if isinstance(frame, RTVIClientMessageFrame) and frame.type == PULSAR:
                if self._al_pulsar_sin_voz:
                    await self._al_pulsar_sin_voz()
                return
        await self.push_frame(frame, direction)


class ControlPushToTalk(FrameProcessor):
    """Convierte pulsar y soltar en el inicio y el fin del Turno del usuario.

    Pulsar abre el Turno (y con él la Interrupción) y empieza el segmento de voz
    del STT; soltar cierra el segmento, tras `RETRASO_FIN_DE_VOZ_S`, y propone el
    fin del Turno. No hay detector de turnos. En manos libres, pulsar no hace nada.
    """

    def __init__(self, modo: ModoDeEscucha):
        super().__init__()
        self._modo = modo
        self._pulsado = False
        self._soltando = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if isinstance(frame, RTVIClientMessageFrame):
            if frame.type == PULSAR:
                await self._pulsar()
            elif frame.type == SOLTAR:
                await self._soltar()

    async def _pulsar(self):
        if self._pulsado or self._modo.manos_libres:
            return
        if self._soltando:
            # Se vuelve a pulsar antes de cerrar el segmento anterior: se cierra ya.
            await self.cancel_task(self._soltando)
            await self._cerrar_segmento()
        self._pulsado = True
        await self.push_frame(ProposedUserStartedSpeakingFrame())
        await self.push_frame(VADUserStartedSpeakingFrame())

    async def _soltar(self):
        if not self._pulsado:
            return
        self._pulsado = False
        self._soltando = self.create_task(self._cerrar_segmento_con_retraso())

    async def _cerrar_segmento_con_retraso(self):
        await asyncio.sleep(RETRASO_FIN_DE_VOZ_S)
        await self._cerrar_segmento()

    async def _cerrar_segmento(self):
        self._soltando = None
        await self.push_frame(VADUserStoppedSpeakingFrame())
        await self.push_frame(ProposedUserStoppedSpeakingFrame())


class ControlCallar(FrameProcessor):
    """Callar: la misma Interrupción que pulsar, pero sin Turno del usuario.

    No pasa por las estrategias de turno, así que funciona igual en los dos Modos.
    """

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if isinstance(frame, RTVIClientMessageFrame) and frame.type == CALLAR:
            await self.broadcast_interruption()


class FinAlSoltar(BaseUserTurnStopStrategy):
    """En push-to-talk, el Turno del usuario acaba al soltar, cuando ya está transcrito.

    Espera las dos cosas: el fin propuesto (soltar) y la transcripción final del
    segmento, tenga palabras o no. Así un pulsar y soltar sin voz cierra el Turno
    enseguida, sin esperar al vigilante de `user_turn_stop_timeout`.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._soltado = False
        self._transcrito = False

    @property
    def resolves_proposed_turn_stop_frames(self) -> bool:
        return True

    async def handle_user_turn_started(self):
        self._soltado = self._transcrito = False

    async def process_frame(self, frame: Frame):
        if isinstance(frame, ProposedUserStoppedSpeakingFrame):
            self._soltado = True
        elif isinstance(frame, TranscriptionFrame) and frame.finalized:
            self._transcrito = True
        elif isinstance(frame, TranscriptionFinalizedFrame):
            self._transcrito = True
        if self._soltado and self._transcrito:
            self._soltado = self._transcrito = False
            await self.report_user_turn_stopped()


ESCUCHANDO = "escuchando"
PENSANDO = "pensando"
HABLANDO = "hablando"
REPOSO = "reposo"


def mensaje_de_estado(estado: str) -> dict:
    """El `server-message` RTVI con el estado del asistente."""
    return {"tipo": "estado", "estado": estado}


class EstadoDelAsistente(FrameProcessor):
    """Le dice al cliente qué hace el asistente: escuchando, pensando, hablando o en reposo.

    Va entre el LLM y el TTS: ve bajar los Turnos del usuario y las respuestas del
    LLM, y subir desde la salida el habla del asistente. Solo avisa de los cambios.

    El fin del Turno del usuario no se toma de `UserStoppedSpeakingFrame`: ese
    frame no dice si el Turno tuvo palabras (y habrá respuesta) o fue vacío, y
    llega antes que la respuesta del LLM, así que el estado pasaría por «reposo»
    antes de «pensando». Lo avisa el agregador del usuario con
    `fin_del_turno_del_usuario`.
    """

    def __init__(self):
        super().__init__()
        self._usuario_habla = False
        self._pensando = False
        self._respuesta_con_texto = False
        self._asistente_habla = False
        self._estado = REPOSO

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        match frame:
            case UserStartedSpeakingFrame():
                self._usuario_habla = True
            case LLMFullResponseStartFrame():
                self._pensando, self._respuesta_con_texto = True, False
            case LLMTextFrame():
                self._respuesta_con_texto = True
            case LLMFullResponseEndFrame() if not self._respuesta_con_texto:
                self._pensando = False
            case InterruptionFrame():
                self._pensando = False
            case BotStartedSpeakingFrame():
                self._pensando, self._asistente_habla = False, True
            case BotStoppedSpeakingFrame():
                self._asistente_habla = False
            case _:
                return
        await self._avisar()

    async def fin_del_turno_del_usuario(self, con_palabras: bool):
        self._usuario_habla = False
        if con_palabras:
            self._pensando = True
        await self._avisar()

    async def _avisar(self):
        if self._usuario_habla:
            estado = ESCUCHANDO
        elif self._asistente_habla:
            estado = HABLANDO
        elif self._pensando:
            estado = PENSANDO
        else:
            estado = REPOSO
        if estado != self._estado:
            self._estado = estado
            await self.push_frame(RTVIServerMessageFrame(data=mensaje_de_estado(estado)))
