"""STT `type = "parakeet"`: parakeet-server, segment by segment.

parakeet-server mimics OpenAI's `POST /v1/audio/transcriptions` and only accepts
WAV. Each voice segment (from press to release) goes in one request.
"""

from collections.abc import AsyncGenerator

import httpx
from loguru import logger
from pipecat.frames.frames import ErrorFrame, Frame, TranscriptionFinalizedFrame, TranscriptionFrame
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.utils.time import time_now_iso8601

from eclipse.adapters import deadline
from eclipse.adapters.deadline import OnDeadline, deadline_missed

SAMPLE_RATE = 16000
"""The one Parakeet expects; the segment is resampled to it."""


class SttParakeet(SegmentedSTTService):
    """Transcribes each voice segment with parakeet-server.

    A segment without words (or that could not be transcribed) ends with
    `TranscriptionFinalizedFrame`: the Turn closes right away and without a
    response, instead of waiting for the end-of-Turn watchdog.

    Exception to «domain rules go in their own processors»: closing the Turn of
    an empty segment is a Turn rule, but only the STT knows a segment has ended
    without words; `SegmentedSTTService` emits nothing in that case, so a
    separate processor would have nothing to observe. The fake (`FakeStt`) does
    the same, and seam 1 guards the rule.
    """

    def __init__(self, *, url: str, on_deadline: OnDeadline | None = None):
        super().__init__(settings=STTSettings(model=None, language=None))
        self._client = httpx.AsyncClient(base_url=url, timeout=deadline.DEADLINE_S)
        self._on_deadline = on_deadline
        """Past the deadline, the server counts as crashed (the supervisor restarts it)."""

    @property
    def segment_sample_rate(self) -> int:
        return SAMPLE_RATE

    def can_generate_metrics(self) -> bool:
        return True

    async def cleanup(self):
        await super().cleanup()
        await self._client.aclose()

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        await self.start_processing_metrics()
        try:
            response = await self._client.post(
                "/v1/audio/transcriptions",
                files={"file": ("segment.wav", audio, "audio/wav")},
                data={"model": "parakeet", "response_format": "json"},
            )
            response.raise_for_status()
            text = response.json()["text"].strip()
        except httpx.TimeoutException:
            yield ErrorFrame(error=deadline_missed(self._on_deadline, "parakeet-server", "transcrito"))
            yield TranscriptionFinalizedFrame()
            return
        except (httpx.HTTPError, KeyError, ValueError) as error:
            yield ErrorFrame(error=f"parakeet-server no ha transcrito el segmento: {error}")
            yield TranscriptionFinalizedFrame()
            return
        finally:
            await self.stop_processing_metrics()
        logger.debug(f"Transcripción: [{text}]")
        if text:
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601())
        else:
            yield TranscriptionFinalizedFrame()
