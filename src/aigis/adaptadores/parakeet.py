"""STT `tipo = "parakeet"`: parakeet-server, por segmentos.

parakeet-server imita `POST /v1/audio/transcriptions` de OpenAI y solo acepta
WAV. Cada segmento de voz (de pulsar a soltar) va en una petición.
"""

from collections.abc import AsyncGenerator, Callable

import httpx
from loguru import logger
from pipecat.frames.frames import ErrorFrame, Frame, TranscriptionFinalizedFrame, TranscriptionFrame
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.utils.time import time_now_iso8601

FRECUENCIA = 16000
"""La que espera Parakeet; el segmento se remuestrea a ella."""

PLAZO_S = 10
"""Tope de una transcripción. Parakeet tarda ~50 ms en la GPU y ~150 ms en la CPU."""


class SttParakeet(SegmentedSTTService):
    """Transcribe cada segmento de voz con parakeet-server.

    Un segmento sin palabras (o que no se pudo transcribir) acaba con
    `TranscriptionFinalizedFrame`: el Turno se cierra enseguida y sin respuesta,
    en vez de esperar al vigilante de fin de Turno.

    Excepción a «las reglas del dominio van en processors propios»: cerrar el
    Turno de un segmento vacío es una regla del Turno, pero solo el STT sabe que
    un segmento ha acabado sin palabras; `SegmentedSTTService` no emite nada en
    ese caso, así que un processor aparte no tendría qué observar. El falso
    (`SttFalso`) hace lo mismo, y la costura 1 vigila la regla.
    """

    def __init__(self, *, url: str, al_agotar_plazo: Callable[[str], None] | None = None):
        super().__init__(settings=STTSettings(model=None, language=None))
        self._cliente = httpx.AsyncClient(base_url=url, timeout=PLAZO_S)
        self._al_agotar_plazo = al_agotar_plazo
        """Pasado el plazo, el servidor se da por caído (lo reinicia el supervisor)."""

    @property
    def segment_sample_rate(self) -> int:
        return FRECUENCIA

    def can_generate_metrics(self) -> bool:
        return True

    async def cleanup(self):
        await super().cleanup()
        await self._cliente.aclose()

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        await self.start_processing_metrics()
        try:
            respuesta = await self._cliente.post(
                "/v1/audio/transcriptions",
                files={"file": ("segmento.wav", audio, "audio/wav")},
                data={"model": "parakeet", "response_format": "json"},
            )
            respuesta.raise_for_status()
            texto = respuesta.json()["text"].strip()
        except httpx.TimeoutException:
            if self._al_agotar_plazo:
                self._al_agotar_plazo(f"parakeet-server no ha transcrito en {PLAZO_S} s")
            yield ErrorFrame(error=f"parakeet-server no ha transcrito en {PLAZO_S} s")
            yield TranscriptionFinalizedFrame()
            return
        except (httpx.HTTPError, KeyError, ValueError) as error:
            yield ErrorFrame(error=f"parakeet-server no ha transcrito el segmento: {error}")
            yield TranscriptionFinalizedFrame()
            return
        finally:
            await self.stop_processing_metrics()
        logger.debug(f"Transcripción: [{texto}]")
        if texto:
            yield TranscriptionFrame(texto, self._user_id, time_now_iso8601())
        else:
            yield TranscriptionFinalizedFrame()
