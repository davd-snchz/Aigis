"""Model server crashes: restarts with backoff and Fault.

Seam 2, like `test_supervisor.py`: the running backend with fake model servers,
which the test makes crash (by killing them) or hang. The test controls the
time of the backoff and of the crash window.
"""

import asyncio
import os
import signal

from eclipse import thresholds
from tests.backend.backend import alive, running_backend, wait_until


def starts_of(installation, server: str) -> list[dict]:
    return [e for e in installation.log("start") if e["server"] == server]


def kill(installation, server: str) -> None:
    """The server crashes: it dies without anybody asking it to."""
    os.kill(starts_of(installation, server)[-1]["pid"], signal.SIGKILL)


async def test_if_a_server_dies_it_restarts_with_backoff_going_through_waking(installation):
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")

        kill(installation, "llama-server")
        await backend.wait_for_state("despertando")
        await wait_until(backend.clock.has_waits)
        await asyncio.sleep(0.3)
        assert len(starts_of(installation, "llama-server")) == 1, "it waits for the backoff"

        backend.clock.advance(1)
        await backend.wait_for_state("despierto")
        assert len(starts_of(installation, "llama-server")) == 2
        assert len(starts_of(installation, "tts-server")) == 1, "the others carry on"
        await wait_until(lambda: device.states()[-1:] == ["reposo"])

    assert device.states() == ["dormido", "despertando", "reposo", "despertando", "reposo"]


async def test_after_restarting_the_tts_the_voice_is_registered_again(installation):
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")

        kill(installation, "tts-server")
        await backend.wait_for_state("despertando")
        await wait_until(backend.clock.has_waits)
        backend.clock.advance(1)
        await backend.wait_for_state("despierto")

    first, second = starts_of(installation, "tts-server")
    assert [v["pid"] for v in installation.log("voice")] == [first["pid"], second["pid"]]


async def test_if_another_server_restarts_the_voice_is_not_registered_again(installation):
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")

        kill(installation, "parakeet-server")
        await backend.wait_for_state("despertando")
        await wait_until(backend.clock.has_waits)
        backend.clock.advance(1)
        await backend.wait_for_state("despierto")

    assert len(installation.log("voice")) == 1


async def crash_and_restart(backend, installation, server: str) -> None:
    """The server crashes and the test lets the backoff pass until it is back."""
    kill(installation, server)
    await backend.wait_for_state("despertando")
    await wait_until(backend.clock.has_waits)
    backend.clock.advance(5)  # more than any backoff of two crashes
    await backend.wait_for_state("despierto")


async def test_after_three_crashes_in_two_minutes_it_goes_into_fault_with_the_reason(installation):
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")
        await crash_and_restart(backend, installation, "llama-server")
        await crash_and_restart(backend, installation, "llama-server")
        assert backend.clock.now < 120

        kill(installation, "llama-server")
        await backend.wait_for_state("averia")

        state = await backend.state()
        assert "llm" in state["motivo"]
        assert state["acepta_voz"] is False
        await wait_until(lambda: device.states()[-1:] == ["averia"])
        [fault] = [
            m["data"] for m in device.messages
            if m.get("type") == "server-message" and m["data"].get("estado") == "averia"
        ]  # fmt: skip
        assert fault["motivo"] == state["motivo"]
        assert len(starts_of(installation, "llama-server")) == 3, "it isn't relaunched"
        await wait_until(
            lambda: not any(alive(e["pid"]) for e in installation.log("start")),
        )


async def test_crashes_older_than_two_minutes_do_not_count(installation):
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")
        await crash_and_restart(backend, installation, "llama-server")
        await crash_and_restart(backend, installation, "tts-server")
        backend.clock.advance(120)

        await crash_and_restart(backend, installation, "llama-server")

        assert (await backend.state())["estado"] == "despierto"


async def into_fault(backend, installation) -> None:
    await crash_and_restart(backend, installation, "llama-server")
    await crash_and_restart(backend, installation, "llama-server")
    kill(installation, "llama-server")
    await backend.wait_for_state("averia")


async def test_the_retry_endpoint_gets_out_of_fault(installation):
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")
        await into_fault(backend, installation)

        response = await backend.http.post("/api/reintentar")

        assert response.status_code == 200
        await backend.wait_for_state("despierto")
        assert (await backend.state())["motivo"] is None
        assert len(starts_of(installation, "tts-server")) == 2
        await crash_and_restart(backend, installation, "llama-server")  # crashes count from zero


async def test_reconnecting_a_device_gets_out_of_fault(installation):
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")
        await into_fault(backend, installation)

        await device.disconnect()
        await backend.connect_device()

        await backend.wait_for_state("despierto")


async def test_an_adapter_timeout_counts_as_a_crash(installation):
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")
        hung = starts_of(installation, "tts-server")[-1]["pid"]
        installation.control("tts-server", "hangs")

        backend.supervisor.server_crashed("tts", "el TTS no contestó a tiempo")

        await backend.wait_for_state("despertando")
        await wait_until(lambda: not alive(hung))
        installation.control("tts-server", "hangs", on=False)
        await wait_until(backend.clock.has_waits)
        backend.clock.advance(1)
        await backend.wait_for_state("despierto")
        assert len(starts_of(installation, "tts-server")) == 2
        assert len(installation.log("voice")) == 2


async def test_adapter_timeouts_also_lead_to_fault(installation):
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await backend.wait_for_state("despierto")
        await crash_and_restart(backend, installation, "llama-server")
        await crash_and_restart(backend, installation, "llama-server")

        backend.supervisor.server_crashed("llm", "el LLM no contestó a tiempo")

        await backend.wait_for_state("averia")
        assert "el LLM no contestó a tiempo" in (await backend.state())["motivo"]


async def test_if_a_server_dies_while_waking_it_is_restarted_too(installation):
    installation.control("llama-server", "loading")
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await wait_until(lambda: starts_of(installation, "llama-server"))

        kill(installation, "llama-server")
        await wait_until(backend.clock.has_waits)
        installation.control("llama-server", "loading", on=False)
        backend.clock.advance(1)

        await backend.wait_for_state("despierto")
        assert len(starts_of(installation, "llama-server")) == 2
        assert len(installation.log("voice")) == 1


async def test_a_server_not_ready_in_time_on_waking_counts_as_a_crash(installation, monkeypatch):
    monkeypatch.setattr(thresholds, "READY_TIMEOUT_S", 0.5)
    installation.control("llama-server", "hangs")
    async with running_backend(installation) as backend:
        await backend.connect_device()
        await wait_until(lambda: starts_of(installation, "llama-server"))
        hung = starts_of(installation, "llama-server")[-1]["pid"]

        await wait_until(lambda: not alive(hung))
        installation.control("llama-server", "hangs", on=False)
        await wait_until(backend.clock.has_waits)
        backend.clock.advance(1)

        await backend.wait_for_state("despierto")
        assert len(starts_of(installation, "llama-server")) == 2
