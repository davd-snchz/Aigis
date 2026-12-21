"""TTS `tipo = "qwentts"`: tts-server de qwentts.cpp, con PCM en streaming.

tts-server imita `POST /v1/audio/speech` de OpenAI: con `response_format: "pcm"`
manda s16le a 24 kHz, mono, a trozos según lo genera. Pipecat trae
`OpenAITTSService`, que habla ese mismo protocolo, pero no sirve aquí:

- rechaza (con un `ErrorFrame`, sin llegar a pedir nada) cualquier `voice` fuera
  de la lista fija de OpenAI (`alloy`, `marin`…), y la de la Persona se registra
  en tts-server con otro nombre (`servidores.VOZ_PERSONA`);
- está obsoleto desde Pipecat 1.18 y desaparece en la 2.0.

Por eso el adaptador es una subclase propia de `TTSService` con el mismo
protocolo. El idioma (`--lang spanish`) lo fija tts-server al arrancar.
"""

from collections.abc import AsyncGenerator, Callable

import httpx
from pipecat.frames.frames import ErrorFrame, Frame, TTSAudioRawFrame
from pipecat.services.settings import TTSSettings
from pipecat.services.tts_service import TTSService

from aigis.servidores import VOZ_PERSONA

FRECUENCIA = 24000
"""La de Qwen3-TTS: PCM s16le mono a 24 kHz."""

PLAZO_S = 10
"""Tope para empezar a recibir audio, y entre trozo y trozo."""


class TtsQwentts(TTSService):
    """Dice cada frase con la voz de la Persona, según llega el audio de tts-server."""

    def __init__(self, *, url: str, al_agotar_plazo: Callable[[str], None] | None = None):
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            sample_rate=FRECUENCIA,
            settings=TTSSettings(model=None, voice=VOZ_PERSONA, language=None),
        )
        self._cliente = httpx.AsyncClient(base_url=url, timeout=PLAZO_S)
        self._al_agotar_plazo = al_agotar_plazo
        """Pasado el plazo, el servidor se da por caído (lo reinicia el supervisor)."""

    def can_generate_metrics(self) -> bool:
        return True

    async def cleanup(self):
        await super().cleanup()
        await self._cliente.aclose()

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        peticion = {"input": text, "voice": self._settings.voice, "response_format": "pcm"}
        try:
            async with self._cliente.stream("POST", "/v1/audio/speech", json=peticion) as respuesta:
                if respuesta.status_code != 200:
                    error = (await respuesta.aread()).decode(errors="replace")
                    yield ErrorFrame(error=f"tts-server ha respondido {respuesta.status_code}: {error}")
                    return
                await self.start_tts_usage_metrics(text)
                resto = b""
                async for trozo in respuesta.aiter_bytes():
                    # Un trozo HTTP puede partir una muestra de 16 bits.
                    trozo, resto = _muestras_enteras(resto + trozo)
                    if trozo:
                        await self.stop_ttfb_metrics()
                        yield TTSAudioRawFrame(trozo, FRECUENCIA, 1, context_id=context_id)
        except httpx.TimeoutException:
            if self._al_agotar_plazo:
                self._al_agotar_plazo(f"tts-server no ha mandado audio en {PLAZO_S} s")
            yield ErrorFrame(error=f"tts-server no ha mandado audio en {PLAZO_S} s")
        except httpx.HTTPError as error:
            yield ErrorFrame(error=f"tts-server no ha dicho la frase: {error}")


def _muestras_enteras(audio: bytes) -> tuple[bytes, bytes]:
    corte = len(audio) - len(audio) % 2
    return audio[:corte], audio[corte:]
