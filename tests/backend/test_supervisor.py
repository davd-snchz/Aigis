"""The model server supervisor: Asleep, waking, awake and Fault.

Seam 2: the running backend, with fake model servers launched as binaries from
`server`, seen through its HTTP API and a WebRTC device. The test controls the
timers' time.
"""

import asyncio
import base64

from eclipse.model_servers import PERSONA_VOICE
from tests.backend.backend import alive, running_backend, wait_until


async def test_on_start_it_is_asleep_and_launches_no_server(installation):
    async with running_backend(installation) as backend:
        state = await backend.state()

    assert state["estado"] == "dormido"
    assert state["acepta_voz"] is False
    assert installation.log("start") == []


SERVERS = ("llama-server", "parakeet-server", "tts-server")


def started(installation) -> set[str]:
    return {e["server"] for e in installation.log("start")}


async def test_connecting_a_device_launches_the_three_servers_at_once(installation):
    for server in SERVERS:
        installation.control(server, "loading")
    async with running_backend(installation) as backend:
        await backend.connect_device()

        await wait_until(lambda: started(installation) == set(SERVERS))
        assert (await backend.state())["estado"] == "despertando"


async def test_it_registers_the_persona_voice_when_the_three_are_ready(installation):
    installation.control("llama-server", "loading")
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await wait_until(lambda: started(installation) == set(SERVERS))
        await asyncio.sleep(0.3)  # plenty of time for it to register too early
        assert installation.log("voice") == []
        assert (await backend.state())["estado"] == "despertando"

        installation.control("llama-server", "loading", on=False)
        await backend.wait_for_state("despierto")

    [registration] = installation.log("voice")
    assert registration["server"] == "tts-server"
    assert registration["voice"]["name"] == PERSONA_VOICE
    assert registration["voice"]["ref_text"] == "Hola, ¿qué tal?"
    assert base64.b64decode(registration["voice"]["wav_b64"]) == b"RIFF"


def contains(argv: list[str], *piece: str) -> bool:
    """`piece` appears contiguously inside `argv`."""
    n = len(piece)
    return any(argv[i : i + n] == list(piece) for i in range(len(argv) - n + 1))


async def wake_and_read_starts(installation) -> dict[str, dict]:
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")
    return {e["server"]: e for e in installation.log("start")}


LLAMA_FIXED = (
    "-ngl 99 -fa on --jinja --reasoning off --reasoning-budget 0 --reasoning-format deepseek"
)


async def test_the_command_line_carries_the_fixed_flags_the_device_and_the_extras(installation):
    installation.config["llm"]["server"].update(
        device="vulkan", extra_args=["-np", "1"], env={"LLAMA_X": "1"}
    )
    installation.config["stt"]["server"].update(device="cpu", extra_args=["--threads", "8"])
    installation.config["tts"]["server"].update(
        device="vulkan",
        extra_args=["--lang", "spanish"],
        env={"GGML_VK_VISIBLE_DEVICES": "0"},
    )

    starts = await wake_and_read_starts(installation)

    root, config = installation.root, installation.config
    llama = starts["llama-server"]
    assert llama["argv"][0] == str(root / "bin/llama-server")
    assert contains(llama["argv"], "-m", str(root / "models/llm.gguf"))
    assert contains(llama["argv"], *LLAMA_FIXED.split())
    assert contains(llama["argv"], "-c", "8192")
    assert contains(llama["argv"], "-dev", "Vulkan0")
    host, port = config["llm"]["url"].removeprefix("http://").split(":")
    assert contains(llama["argv"], "--host", host, "--port", port)
    assert llama["argv"][-2:] == ["-np", "1"]
    assert llama["env"]["LLAMA_X"] == "1"

    parakeet = starts["parakeet-server"]
    assert contains(parakeet["argv"], "--model", str(root / "models/stt.gguf"))
    assert parakeet["env"]["PARAKEET_DEVICE"] == "cpu"
    assert parakeet["argv"][-2:] == ["--threads", "8"]

    tts = starts["tts-server"]
    assert contains(tts["argv"], "--model", str(root / "models/tts.gguf"))
    assert contains(tts["argv"], "--codec", str(root / "models/codec.gguf"))
    assert tts["env"]["GGML_BACKEND"] == "Vulkan0"
    assert tts["env"]["GGML_VK_VISIBLE_DEVICES"] == "0"
    assert tts["argv"][-2:] == ["--lang", "spanish"]


async def test_llama_server_is_launched_with_the_context_of_the_config(installation):
    installation.config["llm"]["context"] = 4096

    starts = await wake_and_read_starts(installation)

    argv = starts["llama-server"]["argv"]
    assert contains(argv, "-c", "4096")
    assert "8192" not in argv


async def test_the_cpu_device_is_translated_for_each_server(installation):
    installation.config["llm"]["server"]["device"] = "cpu"
    installation.config["stt"]["server"]["device"] = "vulkan"
    installation.config["tts"]["server"]["device"] = "cpu"

    starts = await wake_and_read_starts(installation)

    assert contains(starts["llama-server"]["argv"], "-dev", "none")
    assert "Vulkan0" not in starts["llama-server"]["argv"]
    assert starts["parakeet-server"]["env"]["PARAKEET_DEVICE"] == "Vulkan0"
    assert starts["tts-server"]["env"]["GGML_BACKEND"] == "CPU"


async def test_the_env_of_the_config_goes_on_top_of_the_translation(installation):
    installation.config["stt"]["server"]["env"] = {"PARAKEET_DEVICE": "Vulkan1"}

    starts = await wake_and_read_starts(installation)

    assert starts["parakeet-server"]["env"]["PARAKEET_DEVICE"] == "Vulkan1"


async def test_fake_ports_launch_nothing(installation):
    installation.config["stt"] = {"type": "fake"}
    installation.config["tts"] = {"type": "fake"}

    starts = await wake_and_read_starts(installation)

    assert set(starts) == {"llama-server"}


def pids(installation) -> list[int]:
    return [e["pid"] for e in installation.log("start")]


async def test_sleep_unloads_the_servers_even_with_a_device(installation):
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")

        response = await backend.http.post("/api/dormir")

        assert response.status_code == 200
        assert (await backend.state())["estado"] == "dormido"
        assert not any(alive(pid) for pid in pids(installation))
        assert {e["server"] for e in installation.log("sigterm")} == set(SERVERS)


def pid_of(installation, server: str) -> int:
    return next(e["pid"] for e in reversed(installation.log("start")) if e["server"] == server)


async def test_if_sigterm_is_not_enough_it_gets_sigkill_after_five_seconds(installation):
    installation.control("tts-server", "ignores-sigterm")
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")
        tts = pid_of(installation, "tts-server")

        sleep = asyncio.create_task(backend.http.post("/api/dormir"))
        await wait_until(lambda: len(installation.log("sigterm")) == 3)
        await wait_until(backend.clock.has_waits)
        backend.clock.advance(4.9)
        await asyncio.sleep(0.2)
        assert alive(tts)
        assert not sleep.done()

        backend.clock.advance(0.1)
        assert (await sleep).status_code == 200
        assert not alive(tts)


TEN_MINUTES = 10 * 60


async def test_it_sleeps_after_ten_minutes_without_an_active_device(installation):
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")

        await device.disconnect()
        await wait_until(backend.clock.has_waits)
        backend.clock.advance(TEN_MINUTES - 1)
        await asyncio.sleep(0.2)
        assert (await backend.state())["estado"] == "despierto"

        backend.clock.advance(1)
        await backend.wait_for_state("dormido")
        await wait_until(lambda: not any(alive(pid) for pid in pids(installation)))


async def test_with_a_device_connected_it_does_not_sleep(installation):
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")

        backend.clock.advance(10 * TEN_MINUTES)
        await asyncio.sleep(0.2)

        assert (await backend.state())["estado"] == "despierto"


async def test_reconnecting_cancels_the_sleep_timer(installation):
    async with running_backend(installation) as backend:
        first = await backend.connect_device()
        await backend.wait_for_state("despierto")
        await first.disconnect()
        await wait_until(backend.clock.has_waits)
        backend.clock.advance(TEN_MINUTES / 2)

        await backend.connect_device()
        await wait_until(lambda: not backend.clock.has_waits())
        backend.clock.advance(TEN_MINUTES)
        await asyncio.sleep(0.2)

        assert (await backend.state())["estado"] == "despierto"
        assert all(alive(pid) for pid in pids(installation))


async def test_if_it_connects_during_the_unload_it_waits_and_wakes_again(installation):
    installation.control("tts-server", "ignores-sigterm")
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")
        old = pids(installation)
        sleep = asyncio.create_task(backend.http.post("/api/dormir"))
        await wait_until(lambda: len(installation.log("sigterm")) == 3)
        await wait_until(backend.clock.has_waits)

        await backend.connect_device()
        await asyncio.sleep(0.3)
        assert len(pids(installation)) == 3, "it launches nothing until the unload ends"

        backend.clock.advance(5)
        await sleep
        await backend.wait_for_state("despierto")
        assert not any(alive(pid) for pid in old)
        assert started(installation) == set(SERVERS)
        assert len(pids(installation)) == 6


async def test_state_changes_reach_the_client_over_rtvi(installation):
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")
        await wait_until(lambda: device.states()[-1:] == ["reposo"])

        await backend.http.post("/api/dormir")
        await wait_until(lambda: device.states()[-1:] == ["dormido"])

    assert device.states() == ["dormido", "despertando", "reposo", "dormido"]


async def test_while_waking_it_does_not_accept_voice(installation):
    installation.control("llama-server", "loading")
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despertando")
        assert (await backend.state())["acepta_voz"] is False

        installation.control("llama-server", "loading", on=False)
        await backend.wait_for_state("despierto")
        assert (await backend.state())["acepta_voz"] is True
