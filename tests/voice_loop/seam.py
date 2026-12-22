"""Seam 1 utilities, in the style of Pipecat's (`pipecat.tests.utils`).

`Seam` starts the Voice loop built by the production factory over a fake
transport. It acts at the transport's edge (the client's RTVI messages, input
frames) and observes what comes out: the text reaching the fake TTS, the RTVI
messages to the client, the requests to the fake LLM and the history. The fake
adapters' scripts are set from the test.
"""

import asyncio
import itertools
from collections.abc import Callable
from typing import Any

import numpy as np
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

from eclipse.adapters.fakes import (
    FakeDelegatedAgent,
    FakeLlm,
    FakeStt,
    FakeTts,
    FakeTurnAnalyzer,
    FakeVad,
)
from eclipse.config import Config
from eclipse.delegation import DelegationManager, create_delegated_agent
from eclipse.voice_loop import build_voice_loop

MIC_CHUNK_S = 0.02
"""The fake mic sends silence in 20 ms chunks, like a WebRTC track."""


class _FakeInput(BaseInputTransport):
    """A mic that is always open, in real time, like the browser's.

    It sends silence, or voice (a tone) while `speaking`.
    """

    speaking = False

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self.set_transport_ready(frame)
        self._mic = self.create_task(self._send_silence())

    async def stop(self, frame: EndFrame):
        await self.cancel_task(self._mic)
        await super().stop(frame)

    async def cancel(self, frame: CancelFrame):
        await self.cancel_task(self._mic)
        await super().cancel(frame)

    async def _send_silence(self):
        rate = self.sample_rate
        samples = int(rate * MIC_CHUNK_S)
        silence = b"\0" * samples * 2
        voice = (np.sin(np.arange(samples) * 2 * np.pi * 220 / rate) * 8000).astype(np.int16).tobytes()
        while True:
            chunk = voice if self.speaking else silence
            await self.push_audio_frame(InputAudioRawFrame(chunk, rate, 1))
            await asyncio.sleep(MIC_CHUNK_S)

    async def message_from_client(self, message: dict):
        # Same as SmallWebRTCInputTransport.push_app_message.
        await self.broadcast_frame(InputTransportMessageFrame, message=message)


class _FakeOutput(BaseOutputTransport):
    """Plays the audio in real time (like `RawAudioTrack`) and keeps the messages to the client."""

    def __init__(self, params: TransportParams):
        super().__init__(params)
        self.messages: list[dict] = []

    async def start(self, frame: StartFrame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def write_frame(self, frame: Frame) -> bool:
        if isinstance(frame, OutputAudioRawFrame):
            await asyncio.sleep(len(frame.audio) / (frame.sample_rate * 2 * frame.num_channels))
            return True
        if isinstance(frame, (OutputTransportMessageFrame, OutputTransportMessageUrgentFrame)):
            self.messages.append(frame.message)
            return True
        return False


class FakeTransport(BaseTransport):
    def __init__(self):
        super().__init__()
        params = TransportParams(audio_in_enabled=True, audio_out_enabled=True)
        self.input_ = _FakeInput(params)
        self.output_ = _FakeOutput(params)

    def input(self) -> BaseInputTransport:
        return self.input_

    def output(self) -> BaseOutputTransport:
        return self.output_


class Seam:
    """The Voice loop, started and seen from the transport's edge.

    Usage: `async with Seam(config) as voice: ...`. The Delegations live in the
    process, not in the connection: to connect again with the same ones, pass
    the `agent` and the `delegations` of a previous Seam.
    """

    def __init__(
        self,
        config: Config,
        *,
        agent: FakeDelegatedAgent | None = None,
        delegations: DelegationManager | None = None,
    ):
        self.transport = FakeTransport()
        self.agent = agent or create_delegated_agent(config.delegated_agent)
        self.delegations = delegations or DelegationManager(self.agent)
        self.loop = build_voice_loop(config, self.transport, delegations=self.delegations)
        self._ids = itertools.count(1)

    # Fake adapters: their `script` is set from the test.

    @property
    def llm(self) -> FakeLlm:
        return self.loop.adapters.llm

    @property
    def stt(self) -> FakeStt:
        return self.loop.adapters.stt

    @property
    def tts(self) -> FakeTts:
        return self.loop.adapters.tts

    @property
    def vad(self) -> FakeVad:
        return self.loop.adapters.vad

    @property
    def turn_analyzer(self) -> FakeTurnAnalyzer:
        return self.loop.adapters.turn_analyzer

    # What is observed.

    @property
    def history(self) -> list[dict]:
        """The conversation's messages, as the context keeps them."""
        return list(self.loop.context.get_messages())

    @property
    def llm_requests(self) -> list[dict]:
        """Each request that would have reached the LLM server (`messages`, `tools`…)."""
        return self.llm.requests

    @property
    def rtvi_messages(self) -> list[dict]:
        """All the RTVI messages sent to the client, in order."""
        return [m for m in self.transport.output_.messages if m.get("label") == "rtvi-ai"]

    def client_messages(self, type: str) -> list[Any]:
        """The `data` field of the RTVI messages of one type (`user-transcription`…)."""
        return [m.get("data") for m in self.rtvi_messages if m.get("type") == type]

    @property
    def states(self) -> list[str]:
        """The assistant states the client has received, in order."""
        return [
            data["estado"]
            for data in self.client_messages("server-message")
            if data.get("tipo") == "estado"
        ]

    # What is done.

    async def client_message(self, type: str, data: Any = None):
        """An RTVI `client-message`, like those the app sends over the data channel."""
        await self.transport.input_.message_from_client(
            {
                "label": "rtvi-ai",
                "type": "client-message",
                "id": str(next(self._ids)),
                "data": {"t": type, "d": data if data is not None else {}},
            }
        )

    async def press(self):
        await self.client_message("pulsar")

    async def release(self):
        await self.client_message("soltar")

    async def start_speaking(self):
        """The mic starts sending voice (for hands-free)."""
        self.transport.input_.speaking = True

    async def stop_speaking(self):
        self.transport.input_.speaking = False

    async def say(self, text: str, seconds: float = 0.4):
        """Speaks into the mic for `seconds` and goes quiet; the fake STT transcribes it as `text`."""
        self.stt.script.append(text)
        await self.start_speaking()
        await asyncio.sleep(seconds)
        await self.stop_speaking()

    async def wait_until(self, condition: Callable[[], object], timeout: float = 5.0):
        """Waits for the condition to hold; fails if it doesn't in time."""
        try:
            async with asyncio.timeout(timeout):
                while not condition():
                    await asyncio.sleep(0.01)
        except TimeoutError:
            raise AssertionError(f"the condition did not hold within {timeout} s") from None

    async def let_run(self, seconds: float):
        """Lets the Voice loop run (to check that something does *not* happen)."""
        await asyncio.sleep(seconds)

    # Start and stop.

    async def __aenter__(self) -> "Seam":
        started = asyncio.Event()

        @self.loop.worker.event_handler("on_pipeline_started")
        async def _started(worker, frame):
            started.set()

        self._runner = WorkerRunner(handle_sigint=False)
        await self._runner.add_workers(self.loop.worker)
        self._running = asyncio.create_task(self._runner.run())
        await asyncio.wait_for(started.wait(), timeout=5)
        return self

    async def __aexit__(self, *exc):
        await self._runner.cancel()
        await asyncio.wait_for(self._running, timeout=5)
