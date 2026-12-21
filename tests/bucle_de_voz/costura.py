"""Utilidades de la costura 1, al estilo de las de Pipecat (`pipecat.tests.utils`).

`Costura` arranca el Bucle de voz que monta la fábrica de producción sobre un
transporte falso. Se actúa por el borde del transporte (mensajes RTVI del
cliente, frames de entrada) y se observa lo que sale: el texto que llega al TTS
falso, los mensajes RTVI hacia el cliente, las peticiones al LLM falso y el
historial. Los guiones de los adaptadores falsos se fijan desde el test.
"""

import asyncio
import itertools
from collections.abc import Callable
from typing import Any

import numpy as np
from pipecat.audio.turn.smart_turn.base_smart_turn import BaseSmartTurn
from pipecat.audio.vad.vad_analyzer import VADAnalyzer, VADParams
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    InputTransportMessageFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
    OutputTransportMessageUrgentFrame,
    StartFrame,
)
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.workers.runner import WorkerRunner

from aigis.adaptadores.falsos import LlmFalso, SttFalso, TtsFalso
from aigis.bucle_de_voz import montar_bucle_de_voz
from aigis.configuracion import Configuracion

TROZO_DE_MICRO_S = 0.02
"""El micro falso manda silencio en trozos de 20 ms, como una pista WebRTC."""


class VadFalso(VADAnalyzer):
    """Oye voz en cuanto el micro falso manda algo distinto del silencio."""

    def __init__(self):
        # Sin umbral de volumen: el falso decide solo por la confianza.
        super().__init__(params=VADParams(min_volume=0))

    def num_frames_required(self) -> int:
        return int(self.sample_rate * TROZO_DE_MICRO_S)

    def voice_confidence(self, buffer: bytes) -> float:
        return 1.0 if any(buffer) else 0.0


class DetectorDeTurnoFalso(BaseSmartTurn):
    """Smart Turn con los veredictos fijados desde el test.

    Cada vez que el usuario deja de hablar, toma el siguiente de `veredictos`
    (True = la frase está completa); agotados, la da por completa.
    """

    def __init__(self):
        super().__init__()
        self.veredictos: list[bool] = []

    def _predict_endpoint(self, audio_array: np.ndarray) -> dict[str, Any]:
        completa = self.veredictos.pop(0) if self.veredictos else True
        return {"prediction": int(completa), "probability": 1.0 if completa else 0.0}


class _EntradaFalsa(BaseInputTransport):
    """Un micro siempre abierto a tiempo real, como el del navegador.

    Manda silencio, o voz (un tono) mientras `hablando`.
    """

    hablando = False

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self.set_transport_ready(frame)
        self._micro = self.create_task(self._mandar_silencio())

    async def stop(self, frame: EndFrame):
        await self.cancel_task(self._micro)
        await super().stop(frame)

    async def cancel(self, frame: CancelFrame):
        await self.cancel_task(self._micro)
        await super().cancel(frame)

    async def _mandar_silencio(self):
        frecuencia = self.sample_rate
        muestras = int(frecuencia * TROZO_DE_MICRO_S)
        silencio = b"\0" * muestras * 2
        voz = (np.sin(np.arange(muestras) * 2 * np.pi * 220 / frecuencia) * 8000).astype(np.int16).tobytes()
        while True:
            trozo = voz if self.hablando else silencio
            await self.push_audio_frame(InputAudioRawFrame(trozo, frecuencia, 1))
            await asyncio.sleep(TROZO_DE_MICRO_S)

    async def mensaje_del_cliente(self, mensaje: dict):
        # Igual que SmallWebRTCInputTransport.push_app_message.
        await self.broadcast_frame(InputTransportMessageFrame, message=mensaje)


class _SalidaFalsa(BaseOutputTransport):
    """Reproduce el audio a tiempo real (como `RawAudioTrack`) y guarda los mensajes al cliente."""

    def __init__(self, params: TransportParams):
        super().__init__(params)
        self.mensajes: list[dict] = []

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def write_frame(self, frame: Frame) -> bool:
        if isinstance(frame, OutputAudioRawFrame):
            await asyncio.sleep(len(frame.audio) / (frame.sample_rate * 2 * frame.num_channels))
            return True
        if isinstance(frame, (OutputTransportMessageFrame, OutputTransportMessageUrgentFrame)):
            self.mensajes.append(frame.message)
            return True
        return False


class TransporteFalso(BaseTransport):
    def __init__(self):
        super().__init__()
        params = TransportParams(audio_in_enabled=True, audio_out_enabled=True)
        self.entrada = _EntradaFalsa(params)
        self.salida = _SalidaFalsa(params)

    def input(self) -> BaseInputTransport:
        return self.entrada

    def output(self) -> BaseOutputTransport:
        return self.salida


class Costura:
    """El Bucle de voz arrancado y visto desde el borde del transporte.

    Uso: `async with Costura(configuracion) as voz: ...`.
    """

    def __init__(self, configuracion: Configuracion):
        self.transporte = TransporteFalso()
        self.vad = VadFalso()
        self.detector_de_turno = DetectorDeTurnoFalso()
        self.bucle = montar_bucle_de_voz(
            configuracion,
            self.transporte,
            vad=self.vad,
            detector_de_turno=self.detector_de_turno,
        )
        self._ids = itertools.count(1)

    # Adaptadores falsos: su `guion` se fija desde el test.

    @property
    def llm(self) -> LlmFalso:
        return self.bucle.llm

    @property
    def stt(self) -> SttFalso:
        return self.bucle.stt

    @property
    def tts(self) -> TtsFalso:
        return self.bucle.tts

    # Lo que se observa.

    @property
    def historial(self) -> list[dict]:
        """Los mensajes de la conversación, tal como los guarda el contexto."""
        return list(self.bucle.contexto.get_messages())

    @property
    def peticiones_llm(self) -> list[dict]:
        """Cada petición que habría llegado al servidor del LLM (`messages`, `tools`…)."""
        return self.llm.peticiones

    @property
    def mensajes_rtvi(self) -> list[dict]:
        """Todos los mensajes RTVI enviados al cliente, en orden."""
        return [m for m in self.transporte.salida.mensajes if m.get("label") == "rtvi-ai"]

    def mensajes_al_cliente(self, tipo: str) -> list[Any]:
        """El campo `data` de los mensajes RTVI de un tipo (`user-transcription`…)."""
        return [m.get("data") for m in self.mensajes_rtvi if m.get("type") == tipo]

    @property
    def estados(self) -> list[str]:
        """Los estados del asistente que ha recibido el cliente, en orden."""
        return [
            datos["estado"]
            for datos in self.mensajes_al_cliente("server-message")
            if datos.get("tipo") == "estado"
        ]

    # Lo que se hace.

    async def mensaje_cliente(self, tipo: str, datos: Any = None):
        """Un `client-message` RTVI, como los que manda la app por el data channel."""
        await self.transporte.entrada.mensaje_del_cliente(
            {
                "label": "rtvi-ai",
                "type": "client-message",
                "id": str(next(self._ids)),
                "data": {"t": tipo, "d": datos if datos is not None else {}},
            }
        )

    async def pulsar(self):
        await self.mensaje_cliente("pulsar")

    async def soltar(self):
        await self.mensaje_cliente("soltar")

    async def empezar_a_hablar(self):
        """El micro empieza a mandar voz (para manos libres)."""
        self.transporte.entrada.hablando = True

    async def dejar_de_hablar(self):
        self.transporte.entrada.hablando = False

    async def decir(self, texto: str, segundos: float = 0.4):
        """Habla `segundos` al micro y calla; el STT falso lo transcribe como `texto`."""
        self.stt.guion.append(texto)
        await self.empezar_a_hablar()
        await asyncio.sleep(segundos)
        await self.dejar_de_hablar()

    async def esperar(self, condicion: Callable[[], object], timeout: float = 5.0):
        """Espera a que se cumpla la condición; falla si no se cumple a tiempo."""
        try:
            async with asyncio.timeout(timeout):
                while not condicion():
                    await asyncio.sleep(0.01)
        except TimeoutError:
            raise AssertionError(f"no se cumplió la condición en {timeout} s") from None

    async def durante(self, segundos: float):
        """Deja correr el Bucle de voz (para comprobar que algo *no* ocurre)."""
        await asyncio.sleep(segundos)

    # Arranque y parada.

    async def __aenter__(self) -> "Costura":
        arrancado = asyncio.Event()

        @self.bucle.worker.event_handler("on_pipeline_started")
        async def _arrancado(worker, frame):
            arrancado.set()

        self._runner = WorkerRunner(handle_sigint=False)
        await self._runner.add_workers(self.bucle.worker)
        self._ejecucion = asyncio.create_task(self._runner.run())
        await asyncio.wait_for(arrancado.wait(), timeout=5)
        return self

    async def __aexit__(self, *excepcion):
        await self._runner.cancel()
        await asyncio.wait_for(self._ejecucion, timeout=5)
