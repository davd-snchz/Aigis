"""TTS `type = "qwentts"`: qwentts.cpp's tts-server, with streamed PCM.

tts-server mimics OpenAI's `POST /v1/audio/speech`: with `response_format: "pcm"`
it sends s16le at 24 kHz, mono, in chunks as it generates it. Pipecat ships
`OpenAITTSService`, which speaks that same protocol, but it doesn't do here:

- it rejects (with an `ErrorFrame`, without making any request) any `voice`
  outside OpenAI's fixed list (`alloy`, `marin`…), and the Persona's is
  registered in tts-server under another name (`model_servers.PERSONA_VOICE`);
- it is deprecated since Pipecat 1.18 and goes away in 2.0.

So the adapter is our own `TTSService` subclass with the same protocol. The
language (`--lang spanish`) is set by tts-server at startup.
"""

from collections.abc import AsyncGenerator

import httpx
from pipecat.frames.frames import ErrorFrame, Frame, TTSAudioRawFrame
from pipecat.services.settings import TTSSettings
from pipecat.services.tts_service import TTSService

from eclipse.adapters import deadline
from eclipse.adapters.deadline import OnDeadline, deadline_missed
from eclipse.model_servers import PERSONA_VOICE

SAMPLE_RATE = 24000
"""Qwen3-TTS's: PCM s16le mono at 24 kHz."""


class TtsQwentts(TTSService):
    """Says each sentence with the Persona's voice, as the audio arrives from tts-server."""

    def __init__(self, *, url: str, on_deadline: OnDeadline | None = None):
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            sample_rate=SAMPLE_RATE,
            settings=TTSSettings(model=None, voice=PERSONA_VOICE, language=None),
        )
        self._client = httpx.AsyncClient(base_url=url, timeout=deadline.DEADLINE_S)
        self._on_deadline = on_deadline
        """Past the deadline, the server counts as crashed (the supervisor restarts it)."""

    def can_generate_metrics(self) -> bool:
        return True

    async def cleanup(self):
        await super().cleanup()
        await self._client.aclose()

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        request = {"input": text, "voice": self._settings.voice, "response_format": "pcm"}
        try:
            async with self._client.stream("POST", "/v1/audio/speech", json=request) as response:
                if response.status_code != 200:
                    error = (await response.aread()).decode(errors="replace")
                    yield ErrorFrame(error=f"tts-server ha respondido {response.status_code}: {error}")
                    return
                await self.start_tts_usage_metrics(text)
                rest = b""
                async for chunk in response.aiter_bytes():
                    # An HTTP chunk can split a 16-bit sample.
                    chunk, rest = _whole_samples(rest + chunk)
                    if chunk:
                        await self.stop_ttfb_metrics()
                        yield TTSAudioRawFrame(chunk, SAMPLE_RATE, 1, context_id=context_id)
        except httpx.TimeoutException:
            yield ErrorFrame(error=deadline_missed(self._on_deadline, "tts-server", "mandado audio"))
        except httpx.HTTPError as error:
            yield ErrorFrame(error=f"tts-server no ha dicho la frase: {error}")


def _whole_samples(audio: bytes) -> tuple[bytes, bytes]:
    cut = len(audio) - len(audio) % 2
    return audio[:cut], audio[cut:]
