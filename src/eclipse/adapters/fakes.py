"""`type = "fake"` adapters of the LLM, the STT, the TTS, the VAD, the turn analyzer and the
Delegated agent: no GPU and no network.

They are real Pipecat services with the bare minimum replaced, so the Voice
loop runs as in production. Each one follows a `script` that can be set from
outside (the seam 1 tests); with the script exhausted they use a default
response, so the UI can be developed without models.
"""

import asyncio
import json
import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

import numpy as np
from openai.types.chat.chat_completion_chunk import (
    ChatCompletionChunk,
    Choice,
    ChoiceDelta,
    ChoiceDeltaToolCall,
    ChoiceDeltaToolCallFunction,
)
from pipecat.audio.turn.smart_turn.base_smart_turn import BaseSmartTurn
from pipecat.audio.vad.vad_analyzer import VADAnalyzer, VADParams
from pipecat.frames.frames import (
    Frame,
    TranscriptionFinalizedFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
)
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.utils.time import time_now_iso8601

from eclipse.adapters.llm import LocalLlm
from eclipse.delegation import Resultado

DEFAULT_TRANSCRIPT = "Esto es una transcripción de prueba."
DEFAULT_RESPONSE = "Esto es una respuesta de prueba."
DEFAULT_RESULT = Resultado(ok=True, texto="Esto es el resultado de una Delegación de prueba.")


@dataclass(frozen=True)
class WithReasoning:
    """A `script` response preceded by reasoning in `reasoning_content`."""

    reasoning: str
    text: str


@dataclass(frozen=True)
class ToolCall:
    """A `script` response that is a tool call, without text.

    It arrives in two chunks, as from llama-server: first the name and then the arguments.
    """

    name: str
    arguments: dict


class FakeLlm(LocalLlm):
    """The production LLM service with a fake HTTP client.

    It runs the real streaming loop (and `LocalLlm`'s reasoning filter); only
    `create_client` is replaced. Each `script` entry is a complete response
    (text, `WithReasoning` or `ToolCall`), sent word by word.
    """

    def __init__(self, *, system_instruction: str, chunk_delay: float = 0.01):
        self.script: list[str | WithReasoning | ToolCall] = []
        self.requests: list[dict] = []
        """Each request as it would have been sent to the server (`messages`, `tools`…)."""
        self.chunk_delay = chunk_delay
        super().__init__(url="http://fake", system_instruction=system_instruction)

    def create_client(self, *args, **kwargs):
        return _FakeClient(self)

    def _next_response(self, request: dict) -> "_Stream":
        self.requests.append(request)
        response = self.script.pop(0) if self.script else DEFAULT_RESPONSE
        if isinstance(response, ToolCall):
            return _Stream(_tool_call_chunks(response), self.chunk_delay)
        chunks = []
        if isinstance(response, WithReasoning):
            chunks += [_chunk(reasoning_content=w) for w in _words(response.reasoning)]
            response = response.text
        chunks += [_chunk(content=word) for word in _words(response)]
        return _Stream(chunks, self.chunk_delay)


def _tool_call_chunks(call: ToolCall) -> list[ChatCompletionChunk]:
    def chunk(function: ChoiceDeltaToolCallFunction, **fields) -> ChatCompletionChunk:
        return _chunk(tool_calls=[ChoiceDeltaToolCall(index=0, function=function, **fields)])

    return [
        chunk(ChoiceDeltaToolCallFunction(name=call.name), id="call-1", type="function"),
        chunk(ChoiceDeltaToolCallFunction(arguments=json.dumps(call.arguments))),
    ]


def _words(text: str) -> list[str]:
    return re.findall(r"\S+\s*", text)


def _chunk(**delta) -> ChatCompletionChunk:
    # `reasoning_content` is not an OpenAI field: llama-server adds it to the delta.
    return ChatCompletionChunk(
        id="fake",
        choices=[Choice(index=0, delta=ChoiceDelta(**delta), finish_reason=None)],
        created=0,
        model="fake",
        object="chat.completion.chunk",
    )


class _Stream:
    def __init__(self, chunks: list[ChatCompletionChunk], delay: float):
        self._chunks, self._delay = chunks, delay

    def __aiter__(self):
        return self._generate()

    async def _generate(self):
        for chunk in self._chunks:
            await asyncio.sleep(self._delay)
            yield chunk

    async def close(self):
        pass


class _FakeClient:
    """What `BaseOpenAILLMService` uses of `AsyncOpenAI`: `chat.completions.create` and `close`."""

    def __init__(self, llm: FakeLlm):
        self.chat = self
        self.completions = self
        self._llm = llm

    async def create(self, **request) -> _Stream:
        return self._llm._next_response(request)

    async def close(self):
        pass


class FakeStt(SegmentedSTTService):
    """Transcribes each voice segment with the next `script` entry.

    An empty entry is a segment without words: there is no transcription, only
    the notice that the segment is already transcribed.
    """

    def __init__(self):
        super().__init__(settings=STTSettings(model=None, language=None))
        self.script: list[str] = []

    @property
    def wants_wav_segments(self) -> bool:
        return False

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        text = self.script.pop(0) if self.script else DEFAULT_TRANSCRIPT
        if text:
            yield TranscriptionFrame(text, "", time_now_iso8601())
        else:
            yield TranscriptionFinalizedFrame()


class FakeTts(TTSService):
    """Turns each sentence into silence, lasting in proportion to its words.

    `texts` keeps what reached the TTS, sentence by sentence.
    """

    SAMPLE_RATE = 24000

    def __init__(self, *, seconds_per_word: float = 0.05):
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            sample_rate=self.SAMPLE_RATE,
            settings=TTSSettings(model=None, voice=None, language=None),
        )
        self.texts: list[str] = []
        self.seconds_per_word = seconds_per_word

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        self.texts.append(text)
        samples = int(self.SAMPLE_RATE * self.seconds_per_word * max(1, len(text.split())))
        audio = b"\0" * samples * 2
        step = self.SAMPLE_RATE * 2 // 50  # 20 ms chunks
        for start in range(0, len(audio), step):
            yield TTSAudioRawFrame(
                audio[start : start + step], self.SAMPLE_RATE, 1, context_id=context_id
            )


class FakeVad(VADAnalyzer):
    """Hears voice as soon as anything other than silence arrives (seam 1's fake mic sends a tone)."""

    def __init__(self):
        # No volume threshold: the fake decides by confidence alone.
        super().__init__(params=VADParams(min_volume=0))

    def num_frames_required(self) -> int:
        return int(self.sample_rate * 0.02)

    def voice_confidence(self, buffer: bytes) -> float:
        return 1.0 if any(buffer) else 0.0


class FakeTurnAnalyzer(BaseSmartTurn):
    """Smart Turn with the verdicts set from the test.

    Each time the user stops speaking, it takes the next one of `verdicts`
    (True = the sentence is complete); once exhausted, it takes it as complete.
    """

    def __init__(self):
        super().__init__()
        self.verdicts: list[bool] = []

    def _predict_endpoint(self, audio_array: np.ndarray) -> dict[str, Any]:
        complete = self.verdicts.pop(0) if self.verdicts else True
        return {"prediction": int(complete), "probability": 1.0 if complete else 0.0}


class FakeDelegatedAgent:
    """Answers each brief with the next `script` entry, after `seconds` of work.

    An exception in the `script` is an agent that breaks: it is raised instead of
    returning a Result. `briefs` keeps what it has been asked, in order.
    """

    name = "Agente falso"

    def __init__(self, *, seconds: float = 0.0):
        self.script: list[Resultado | Exception] = []
        self.briefs: list[str] = []
        self.seconds = seconds

    async def run(self, brief: str) -> Resultado:
        self.briefs.append(brief)
        result = self.script.pop(0) if self.script else DEFAULT_RESULT
        await asyncio.sleep(self.seconds)
        if isinstance(result, Exception):
            raise result
        return result
