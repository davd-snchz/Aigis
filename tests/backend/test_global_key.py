"""The push-to-talk global key: the local press and release endpoints.

Seam 2: the running backend with the fake model servers. The key acts on the
Active device, even if the app doesn't have the focus: the device sends neither
press nor release.
"""

import asyncio

from tests.backend.backend import running_backend, wait_until
from tests.backend.cli import run_cli


async def idle(backend):
    device = await backend.connect_device()
    await backend.wait_for_state("despierto")
    await wait_until(lambda: device.states()[-1:] == ["reposo"])
    return device


async def test_pressing_and_releasing_the_key_make_a_turn_on_the_active_device(installation):
    installation.create_file("control/llama-server.response", "Hola.")
    async with running_backend(installation) as backend:
        pc = await idle(backend)
        installation.create_file("control/parakeet-server.text", "qué hora es")

        (await backend.http.post("/api/pulsar")).raise_for_status()
        await wait_until(lambda: pc.states()[-1:] == ["escuchando"])
        (await backend.http.post("/api/soltar")).raise_for_status()
        await wait_until(
            lambda: len(installation.log("chat")) == 1 and pc.states()[-1:] == ["reposo"]
        )

    request = installation.log("chat")[0]
    assert [(m["role"], m["content"].strip()) for m in request["messages"][1:]] == [
        ("user", "qué hora es")
    ]
    assert pc.states()[-4:] == ["escuchando", "pensando", "hablando", "reposo"]


def flush_notices(device) -> list:
    return [
        m
        for m in device.rtvi_messages("server-message")
        if m.get("tipo") == "vaciar_reproduccion"
    ]


async def test_pressing_the_key_asks_the_client_to_flush_its_playback(installation):
    async with running_backend(installation) as backend:
        pc = await idle(backend)

        (await backend.http.post("/api/pulsar")).raise_for_status()
        await wait_until(lambda: flush_notices(pc))
        (await backend.http.post("/api/soltar")).raise_for_status()
        await wait_until(lambda: pc.states()[-1:] == ["reposo"])

    assert flush_notices(pc) == [{"tipo": "vaciar_reproduccion"}]


async def test_without_an_active_device_the_key_does_nothing_and_does_not_wake(installation):
    async with running_backend(installation) as backend:
        for endpoint in ("/api/pulsar", "/api/soltar"):
            response = await backend.http.post(endpoint)
            assert response.status_code == 200
            assert response.json() == {"dispositivo_activo": False}

        assert (await backend.state())["estado"] == "dormido"
        assert installation.log("start") == []


async def ptt(installation, action: str):
    return await asyncio.to_thread(
        run_cli, "--config", str(installation.root / "config.toml"), "ptt", action
    )


async def test_ptt_press_and_release_call_the_key_endpoints(installation):
    installation.create_file("control/llama-server.response", "Hola.")
    async with running_backend(installation) as backend:
        pc = await idle(backend)
        installation.create_file("control/parakeet-server.text", "qué hora es")

        press = await ptt(installation, "press")
        await wait_until(lambda: pc.states()[-1:] == ["escuchando"])
        release = await ptt(installation, "release")
        await wait_until(lambda: len(installation.log("chat")) == 1)

    assert (press.code, release.code) == (0, 0), press.text + release.text


async def test_ptt_without_a_backend_only_leaves_the_error_in_the_log(installation):
    installation.with_free_ports()
    installation.write_config()

    output = await ptt(installation, "press")

    assert output.code == 1
    assert "/api/pulsar" in output.text
    assert "Traceback" not in output.text
