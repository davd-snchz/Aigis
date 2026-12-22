"""The backend running inside the test, with time in the test's hands.

It is built with the same factory as `eclipse servir` (`eclipse.web.create_app`)
and spoken to as the client would: HTTP for the endpoints and WebRTC to connect
a device. The model servers are the installation's fakes.
"""

import asyncio
import heapq
import itertools
import json
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
import uvicorn
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import AudioStreamTrack, MediaStreamError

from eclipse.config import load
from eclipse.supervisor import Supervisor
from eclipse.web import create_app


class FakeClock:
    """Replaces `asyncio.sleep` in the domain's timers."""

    def __init__(self):
        self.now = 0.0
        self._waits: list[tuple[float, int, asyncio.Future]] = []
        self._order = itertools.count()

    async def wait(self, seconds: float) -> None:
        future = asyncio.get_running_loop().create_future()
        heapq.heappush(self._waits, (self.now + seconds, next(self._order), future))
        await future

    def advance(self, seconds: float) -> None:
        self.now += seconds
        while self._waits and self._waits[0][0] <= self.now:
            _, _, future = heapq.heappop(self._waits)
            if not future.done():
                future.set_result(None)

    def has_waits(self) -> bool:
        return any(not future.done() for _, _, future in self._waits)


async def wait_until(condition: Callable[[], bool], timeout_s: float = 10) -> None:
    """Waits in real time for something happening in another process to hold."""
    limit = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() > limit:
            raise AssertionError(f"did not hold within {timeout_s} s: {condition.__doc__ or condition}")
        await asyncio.sleep(0.02)


def alive(pid: int) -> bool:
    """The process exists and is not a zombie."""
    try:
        with open(f"/proc/{pid}/status") as status:
            return not any(l.startswith("State:") and "Z" in l.split()[1] for l in status)
    except FileNotFoundError:
        return False


class Device:
    """A minimal WebRTC client, like the app: mic (silence), RTVI messages and speaker."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.messages: list[dict] = []
        self.samples_with_sound = 0
        """Non-zero samples that have arrived over the assistant's audio track."""
        # No STUN: by default aiortc asks a public one and takes 5 s without a network.
        self._pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self._channel = None
        self._ids = itertools.count(1)
        self._speaker: asyncio.Task | None = None

    async def connect(self) -> "Device":
        self._channel = channel = self._pc.createDataChannel("rtvi")
        channel.on("message", lambda m: self.messages.append(json.loads(m)))
        channel.on("open", lambda: self._send("client-ready", {"version": "1.2.0", "about": {}}))
        self._pc.addTrack(AudioStreamTrack())
        self._pc.on("track", self._listen)
        await self._pc.setLocalDescription(await self._pc.createOffer())
        async with httpx.AsyncClient(base_url=self.base_url) as client:
            response = await client.post(
                "/api/offer", json={"sdp": self._pc.localDescription.sdp, "type": "offer"}
            )
        response.raise_for_status()
        response = response.json()
        self.pc_id = response["pc_id"]
        await self._pc.setRemoteDescription(
            RTCSessionDescription(sdp=response["sdp"], type=response["type"])
        )
        return self

    async def disconnect(self) -> None:
        if self._speaker:
            self._speaker.cancel()
        await self._pc.close()

    def connection_closed(self) -> bool:
        """The backend has closed the connection (or it was closed from here)."""
        return self._pc.connectionState in ("closed", "failed")

    def _send(self, type: str, data: dict) -> None:
        message = {"label": "rtvi-ai", "type": type, "id": str(next(self._ids)), "data": data}
        self._channel.send(json.dumps(message))

    def client_message(self, type: str, data: dict | None = None) -> None:
        """An RTVI `client-message`, like those the app sends."""
        self._send("client-message", {"t": type, "d": data or {}})

    def press(self) -> None:
        self.client_message("pulsar")

    def release(self) -> None:
        self.client_message("soltar")

    def rtvi_messages(self, type: str) -> list:
        """The `data` field of the RTVI messages of one type."""
        return [m.get("data") for m in self.messages if m.get("type") == type]

    def _listen(self, track) -> None:
        if track.kind == "audio":
            self._speaker = asyncio.create_task(self._play(track))

    async def _play(self, track) -> None:
        try:
            while True:
                frame = await track.recv()
                self.samples_with_sound += int((frame.to_ndarray() != 0).sum())
        except MediaStreamError:
            pass

    def states(self) -> list[str]:
        """The assistant states that have arrived over RTVI, in order."""
        return [
            m["data"]["estado"]
            for m in self.messages
            if m.get("type") == "server-message" and m["data"].get("tipo") == "estado"
        ]


class Backend:
    supervisor: Supervisor
    """The backend's own, for what the Voice loop (not the client) tells it in production."""

    def __init__(self, base_url: str, clock: FakeClock):
        self.base_url = base_url
        self.clock = clock
        self.http = httpx.AsyncClient(base_url=base_url)
        self._devices: list[Device] = []

    async def state(self) -> dict:
        response = await self.http.get("/api/estado")
        response.raise_for_status()
        return response.json()

    async def wait_for_state(self, state: str, timeout_s: float = 10) -> None:
        limit = time.monotonic() + timeout_s
        while (current := (await self.state())["estado"]) != state:
            if time.monotonic() > limit:
                raise AssertionError(f"the state is still {current!r}, expected {state!r}")
            await asyncio.sleep(0.02)

    async def connect_device(self) -> Device:
        device = await Device(self.base_url).connect()
        self._devices.append(device)
        return device

    async def close(self) -> None:
        for device in self._devices:
            await device.disconnect()
        await self.http.aclose()


@asynccontextmanager
async def running_backend(
    installation, clock: FakeClock | None = None, client=None
) -> AsyncIterator[Backend]:
    clock = clock or FakeClock()
    installation.with_free_ports()
    installation.config["delegated_agent"] = {"type": "fake"}
    config = load(installation.write_config())
    app = create_app(config, wait=clock.wait, now=lambda: clock.now, client=client)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=config.web.host,
            port=config.web.port,
            log_level="warning",
        )
    )
    task = asyncio.create_task(server.serve())
    await wait_until(lambda: server.started or task.done())
    backend = Backend(f"http://{config.web.host}:{config.web.port}", clock)
    backend.supervisor = app.state.supervisor
    try:
        yield backend
    except BaseException:
        await _shut_down(backend, server, task)
        _kill_orphans(installation)
        raise
    await _shut_down(backend, server, task)
    # A backend that has shut down leaves no model servers alive.
    orphans = _kill_orphans(installation)
    assert not orphans, f"model servers alive after shutting the backend down: {orphans}"


async def _shut_down(backend: Backend, server: uvicorn.Server, task: asyncio.Task) -> None:
    await backend.close()
    # So that shutting down doesn't wait for a SIGKILL from the fake clock.
    server.should_exit = True
    while not task.done():
        backend.clock.advance(60)
        await asyncio.sleep(0.02)
    await task


def _kill_orphans(installation) -> list[int]:
    """Kills the fake servers still alive (so as not to leave them after the test) and returns them."""
    orphans = sorted(
        pid for pid in {e["pid"] for e in installation.log("start")} if alive(pid)
    )
    for pid in orphans:
        os.kill(pid, 9)
    return orphans
