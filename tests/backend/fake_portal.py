"""A fake XDG GlobalShortcuts portal on a private session bus.

It follows the interface documented in `org.freedesktop.portal.GlobalShortcuts.xml`,
`org.freedesktop.portal.Request.xml` and `org.freedesktop.host.portal.Registry.xml`
(xdg-desktop-portal): each method returns its request's handle and the result
arrives later, in that request's `Response` signal. The test decides when a
shortcut is activated and deactivated, as the compositor would.
"""

import asyncio
import shutil
import subprocess
from contextlib import asynccontextmanager

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

DESTINATION = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
SHORTCUTS = "org.freedesktop.portal.GlobalShortcuts"
REGISTRY = "org.freedesktop.host.portal.Registry"
REQUEST = "org.freedesktop.portal.Request"


@asynccontextmanager
async def private_bus():
    """A session `dbus-daemon` of its own: yields its address."""
    if shutil.which("dbus-daemon") is None:
        import pytest

        pytest.skip("dbus-daemon is needed")
    daemon = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        address = (await asyncio.to_thread(daemon.stdout.readline)).strip()
        yield address
    finally:
        daemon.terminate()
        daemon.wait()


class FakePortal:
    def __init__(self, address: str):
        self._address = address
        self._bus: MessageBus | None = None
        self.app_id: str | None = None
        """The one the client registered with `Registry.Register`, if it did."""
        self.shortcuts: list[tuple[str, dict]] = []
        """The shortcuts bound with `BindShortcuts`, with their options already without `Variant`."""
        self.session: str | None = None
        self._sessions = 0

    async def start(self) -> "FakePortal":
        self._bus = await MessageBus(bus_address=self._address).connect()
        self._bus.add_message_handler(self._handle)
        await self._bus.request_name(DESTINATION)
        return self

    async def close(self) -> None:
        self._bus.disconnect()

    def _handle(self, message: Message):
        if message.message_type is not MessageType.METHOD_CALL or message.path != PATH:
            return None
        sender = message.sender[1:].replace(".", "_")
        match (message.interface, message.member):
            case (r, "Register") if r == REGISTRY:
                self.app_id = message.body[0]
                return Message.new_method_return(message)
            case (s, "CreateSession") if s == SHORTCUTS:
                options = message.body[0]
                self._sessions += 1
                token = options.get("session_handle_token", Variant("s", f"s{self._sessions}")).value
                self.session = f"{PATH}/session/{sender}/{token}"
                return self._respond(
                    message, sender, options, {"session_handle": Variant("s", self.session)}
                )
            case (s, "BindShortcuts") if s == SHORTCUTS:
                session, shortcuts, _window, options = message.body
                self.shortcuts = [(i, {k: v.value for k, v in o.items()}) for i, o in shortcuts]
                bound = [
                    [i, {"description": o["description"], "trigger_description": Variant("s", "F13")}]
                    for i, o in shortcuts
                ]
                return self._respond(
                    message, sender, options, {"shortcuts": Variant("a(sa{sv})", bound)}
                )
        return None

    def _respond(self, message, sender, options, results) -> Message:
        token = options["handle_token"].value
        request = f"{PATH}/request/{sender}/{token}"

        async def respond():
            # Like the real portal: the result arrives after returning the handle.
            await asyncio.sleep(0.01)
            await self._bus.send(
                Message.new_signal(request, REQUEST, "Response", "ua{sv}", [0, results])
            )

        asyncio.get_running_loop().create_task(respond())
        return Message.new_method_return(message, "o", [request])

    async def activate(self, shortcut: str) -> None:
        await self._emit("Activated", shortcut)

    async def deactivate(self, shortcut: str) -> None:
        await self._emit("Deactivated", shortcut)

    async def _emit(self, signal: str, shortcut: str) -> None:
        await self._bus.send(
            Message.new_signal(PATH, SHORTCUTS, signal, "osta{sv}", [self.session, shortcut, 0, {}])
        )
