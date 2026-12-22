"""Model servers as child processes: how they are launched, when they are ready and how they stop.

The command line comes from each port's `server` subsection plus some flags
fixed in the code per `type`. Ports with `type = "fake"` launch nothing.
"""

import asyncio
import base64
import ctypes
import os
import signal
from dataclasses import dataclass

import httpx

from eclipse import thresholds
from eclipse.config import (
    Config,
    LlmOpenai,
    Persona,
    ServerPort,
    SttParakeet,
    TtsQwentts,
)

WithServer = LlmOpenai | SttParakeet | TtsQwentts
"""The configuration of a port with a real model server (not `fake`)."""

PERSONA_VOICE = "persona"
"""The name the Persona's cloned voice is registered with in tts-server."""

POLL_INTERVAL_S = 0.1
"""How often a server is asked whether it is ready while it loads the model."""


@dataclass(frozen=True)
class Launch:
    """What it takes to launch a server and know when it is ready."""

    name: ServerPort
    argv: list[str]
    env: dict[str, str]
    url: str
    health: tuple[str, ...]
    """Paths that must answer 200 for it to count as ready."""


def launches(config: Config) -> list[Launch]:
    """The servers to launch to Wake, one per real model port."""
    return [
        _launch(name, port)
        for name in ServerPort
        if isinstance(port := getattr(config, name), WithServer)
    ]


LLAMA_FIXED_FLAGS = [
    "-ngl", "99", "-fa", "on", "--jinja",
    "--reasoning", "off", "--reasoning-budget", "0", "--reasoning-format", "deepseek",
]  # fmt: skip
"""llama-server flags that are not configurable: every layer on the GPU and no reasoning.

The context (`-c`) comes from `[llm].context`, the same limit Context trimming uses."""

# `device` translated for each server. With two Vulkan devices (the dGPU and the
# iGPU) `Vulkan0` must be pinned; otherwise llama.cpp splits layers with the iGPU.
LLAMA_DEVICE = {"vulkan": ["-dev", "Vulkan0"], "cpu": ["-dev", "none"]}
PARAKEET_DEVICE = {"vulkan": "Vulkan0", "cpu": "cpu"}  # PARAKEET_DEVICE env var
QWENTTS_DEVICE = {"vulkan": "Vulkan0", "cpu": "CPU"}  # GGML_BACKEND env var


def _launch(name: ServerPort, port: WithServer) -> Launch:
    server = port.server
    listen = ["--host", port.url.host, "--port", str(port.url.port)]
    match port:
        case LlmOpenai():
            argv = ["-m", str(server.model), *listen, "-c", str(port.context), *LLAMA_FIXED_FLAGS]
            argv += LLAMA_DEVICE[server.device]
            env = {}
            health = ("/health", "/v1/models")
        case SttParakeet():
            argv = ["--model", str(server.model), *listen]
            env = {"PARAKEET_DEVICE": PARAKEET_DEVICE[server.device]}
            health = ("/health",)  # parakeet-server has no /v1/models
        case TtsQwentts():
            argv = ["--model", str(server.model), "--codec", str(server.codec), *listen]
            env = {"GGML_BACKEND": QWENTTS_DEVICE[server.device]}
            health = ("/health", "/v1/models")
    return Launch(
        name=name,
        argv=[str(server.binary), *argv, *server.extra_args],
        env=env | server.env,
        url=str(port.url).rstrip("/"),
        health=health,
    )


class Process:
    """A model server launched as a child process of the backend."""

    def __init__(self, launch: Launch, process: asyncio.subprocess.Process):
        self.launch = launch
        self._process = process

    @classmethod
    async def start(cls, launch: Launch) -> "Process":
        process = await asyncio.create_subprocess_exec(
            *launch.argv,
            env=os.environ | launch.env,
            stdin=asyncio.subprocess.DEVNULL,
            preexec_fn=_die_with_the_backend,
        )
        return cls(launch, process)

    async def wait_ready(self) -> None:
        """Returns when every health path answers 200."""
        async with httpx.AsyncClient(base_url=self.launch.url, timeout=2) as client:
            for path in self.launch.health:
                while not await _responds(client, path):
                    await asyncio.sleep(POLL_INTERVAL_S)

    async def wait_exit(self) -> int:
        """Returns when the process exits, with its exit code."""
        return await self._process.wait()

    @property
    def exited(self) -> bool:
        return self._process.returncode is not None

    def kill(self) -> None:
        """Plain SIGKILL: for a hung server, which may not heed SIGTERM."""
        if self._process.returncode is None:
            self._process.kill()

    async def stop(self, wait) -> None:
        """SIGTERM and, if it has not exited after 5 s (measured with `wait`), SIGKILL."""
        if self._process.returncode is None:
            self._process.terminate()
        exited = asyncio.ensure_future(self._process.wait())
        deadline = asyncio.ensure_future(wait(thresholds.SIGTERM_TO_SIGKILL_S))
        await asyncio.wait({exited, deadline}, return_when=asyncio.FIRST_COMPLETED)
        deadline.cancel()
        if not exited.done():
            self._process.kill()
        await exited


_PR_SET_PDEATHSIG = 1

_prctl = ctypes.CDLL(None, use_errno=True).prctl
"""Resolved here, in the parent: in the child of a `fork` of a threaded process only
what takes no locks can be called, and `dlopen` takes them (it could deadlock)."""


def _die_with_the_backend() -> None:
    """In the child, before `exec`: if the backend dies (even by SIGKILL), the
    kernel sends SIGKILL to the server. So no orphans are left holding VRAM.

    Careful: Linux fires it when the *thread* that launched the child dies; they
    must be launched from the event loop's thread, which lives as long as the backend."""
    parent = os.getppid()
    _prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)
    if os.getppid() != parent:  # the backend died before the prctl
        os._exit(1)


async def _responds(client: httpx.AsyncClient, path: str) -> bool:
    try:
        return (await client.get(path)).status_code == 200
    except httpx.TransportError:
        return False


async def register_voice(tts: TtsQwentts, persona: Persona) -> None:
    """Registers the Persona's voice in tts-server. The registration lives only in its memory."""
    voice = {
        "name": PERSONA_VOICE,
        "ref_text": persona.reference_transcript.read_text().strip(),
        "wav_b64": base64.b64encode(persona.reference_audio.read_bytes()).decode(),
    }
    async with httpx.AsyncClient(base_url=str(tts.url), timeout=60) as client:
        response = await client.post("/v1/audio/voices", json=voice)
    response.raise_for_status()
