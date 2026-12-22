"""Active device: a new connection replaces the previous one.

Seam 2: the running backend with the fake model servers and two WebRTC devices.
There is a single conversation: the history and the Delegations belong to the
process, not to the connection.
"""

import asyncio
import json

from eclipse.thresholds import INACTIVITY_BEFORE_SLEEP_S
from tests.backend.backend import running_backend, wait_until


async def idle(backend):
    device = await backend.connect_device()
    await backend.wait_for_state("despierto")
    await wait_until(lambda: device.states()[-1:] == ["reposo"])
    return device


async def turn(installation, device, phrase: str, *, responses: int):
    installation.create_file("control/parakeet-server.text", phrase)
    device.press()
    await wait_until(lambda: device.states()[-1:] == ["escuchando"])
    device.release()
    await wait_until(
        lambda: len(installation.log("chat")) == responses
        and device.states()[-1:] == ["reposo"]
    )


async def test_the_device_that_connects_carries_on_the_same_conversation(installation):
    installation.create_file("control/llama-server.response", "Hola.")
    async with running_backend(installation) as backend:
        pc = await idle(backend)
        await turn(installation, pc, "me llamo Ana", responses=1)

        phone = await idle(backend)
        await turn(installation, phone, "cómo me llamo", responses=2)

    request = installation.log("chat")[-1]
    turns = [(m["role"], m["content"].strip()) for m in request["messages"][1:]]
    assert turns == [
        ("user", "me llamo Ana"),
        ("assistant", "Hola."),
        ("user", "cómo me llamo"),
    ]


def other_device_notices(device) -> list:
    return [m for m in device.rtvi_messages("server-message") if m.get("tipo") == "otro_dispositivo"]


async def test_the_previous_device_gets_the_notice_and_is_disconnected(installation):
    async with running_backend(installation) as backend:
        pc = await idle(backend)

        phone = await idle(backend)

        await wait_until(lambda: pc.connection_closed())
        assert other_device_notices(pc) == [{"tipo": "otro_dispositivo"}]
        assert other_device_notices(phone) == []
        assert not phone.connection_closed()
        assert (await backend.state())["estado"] == "despierto"


def delegations(device) -> dict[str, dict]:
    """How the device sees each Delegation after the last event it has received."""
    views = {}
    for message in device.rtvi_messages("server-message"):
        if message.get("tipo") == "delegacion":
            views[message["delegacion"]["id"]] = message["delegacion"] | {"last_event": message["evento"]}
    return views


def ask_for_delegation(installation, description: str) -> None:
    installation.create_file(
        "control/llama-server.tool",
        json.dumps(
            {"name": "delegar_tarea", "arguments": {"descripcion": description, "encargo": f"{description}, por favor"}}
        ),
    )


async def test_the_new_active_device_receives_the_existing_delegations(installation):
    installation.create_file("control/llama-server.response", "Vale, se lo pido.")
    async with running_backend(installation) as backend:
        pc = await idle(backend)
        ask_for_delegation(installation, "revisar los logs")
        await turn(installation, pc, "pídele que revise los logs", responses=2)
        await wait_until(lambda: [d["last_event"] for d in delegations(pc).values()] == ["anunciada"])

        phone = await idle(backend)
        await wait_until(lambda: delegations(phone))

    [view] = delegations(phone).values()
    assert view["descripcion"] == "revisar los logs"
    assert view["estado"] == "terminada"
    assert view["last_event"] == "anunciada"
    assert view["resultado"] is not None
    assert view["anunciada"] is True
    assert view["agente"] == "Agente falso"
    [view_on_the_pc] = delegations(pc).values()
    assert view["arranque"] == view_on_the_pc["arranque"] != ""


async def test_a_pending_notice_plays_on_the_new_active_device(installation):
    installation.create_file("control/llama-server.response", "Vale, se lo pido.")
    async with running_backend(installation) as backend:
        pc = await idle(backend)
        ask_for_delegation(installation, "revisar los logs")
        await turn(installation, pc, "pídele que revise los logs", responses=2)
        # The user presses again right away: on the PC there is never an Idle for the notice.
        pc.press()
        await wait_until(lambda: pc.states()[-1:] == ["escuchando"])
        assert [d["last_event"] for d in delegations(pc).values()] == ["estado"]

        phone = await idle(backend)
        await wait_until(lambda: [d["last_event"] for d in delegations(phone).values()] == ["anunciada"])
        await wait_until(lambda: phone.samples_with_sound > 0)

    notice = installation.log("chat")[2]["messages"][-1]
    assert "Aviso de una Delegación" in notice["content"]
    assert [d["last_event"] for d in delegations(pc).values()] == ["estado"]


async def test_switching_devices_does_not_start_the_sleep_timer(installation):
    async with running_backend(installation) as backend:
        pc = await idle(backend)
        await idle(backend)
        await wait_until(lambda: pc.connection_closed())
        await asyncio.sleep(0.2)

        backend.clock.advance(INACTIVITY_BEFORE_SLEEP_S)
        await asyncio.sleep(0.2)

        assert (await backend.state())["estado"] == "despierto"
