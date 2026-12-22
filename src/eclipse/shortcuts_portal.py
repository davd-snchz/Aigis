"""The global key daemon: registers the key with the XDG GlobalShortcuts portal.

It is the default trigger on Hyprland, KDE and GNOME: the key works even if the
app doesn't have the focus. `Activated` is press and `Deactivated` is release,
and both are forwarded to the backend through `eclipse.global_key`'s endpoints.
On sway, other wlroots and X11 there is no shortcuts portal: the native binds
call `ptt`.

D-Bus in pure Python (dbus-fast), without GLib. Interface: the portal's XML in
`/usr/share/dbus-1/interfaces/org.freedesktop.portal.GlobalShortcuts.xml` and
`org.freedesktop.host.portal.Registry.xml` (xdg-desktop-portal).
"""

import asyncio
import signal
from collections.abc import Callable

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError
from loguru import logger

from eclipse import global_key

DESTINATION = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
SHORTCUTS = "org.freedesktop.portal.GlobalShortcuts"
REGISTRY = "org.freedesktop.host.portal.Registry"
REQUEST = "org.freedesktop.portal.Request"

APP_ID = __package__
"""The daemon presents itself to the portal with it. On Hyprland, the bind is `global, <APP_ID>:<SHORTCUT>`."""

SHORTCUT = "push-to-talk"
"""The shortcut's id in the portal session."""

DESCRIPTION = "Mantener pulsado para hablar con el asistente"
"""Shown by the desktop's shortcut settings: UI text, in Spanish."""


class PortalUnavailable(Exception):
    """There is no GlobalShortcuts portal on the session bus, or it has refused the shortcut."""


async def daemon(url: str, stop: asyncio.Event | None = None) -> None:
    """Registers the key with the portal and forwards it to the backend at `url` until `stop` (or SIGTERM).

    The key events are forwarded in order, one at a time: a release never
    overtakes its press. If the backend isn't there, the failure only goes to the log.
    """
    if stop is None:
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)

    try:
        bus = await MessageBus().connect()
    except (OSError, ValueError, DBusError) as error:
        raise PortalUnavailable(f"no hay bus de sesión: {error}") from error
    try:
        portal = _Portal(bus)
        try:
            await portal.register(APP_ID)
        except DBusError as error:
            # The portal only accepts an app id with its `<APP_ID>.desktop` installed and its Exec on
            # disk. Before xdg-desktop-portal 1.19 there is no Registry: the app id comes from the cgroup.
            logger.warning(
                f"El portal no acepta el app id {APP_ID!r} ({error.text}): ¿falta "
                f"~/.local/share/applications/{APP_ID}.desktop con la ruta del binario en Exec?"
            )
        key_events: asyncio.Queue[str] = asyncio.Queue()
        try:
            session = await portal.create_session()
            await portal.on_change(session, SHORTCUT, key_events.put_nowait)
            bound = await portal.bind(session, SHORTCUT, DESCRIPTION)
        except DBusError as error:
            raise PortalUnavailable(error.text) from error
        if not bound:
            raise PortalUnavailable("el portal no ha vinculado el atajo")
        logger.info(f"Tecla global registrada en el portal como {APP_ID}:{SHORTCUT}: {bound}")

        async def forward():
            while True:
                action = await key_events.get()
                call = global_key.press if action == "press" else global_key.release
                await asyncio.to_thread(call, url)

        forwarder = asyncio.create_task(forward())
        try:
            await stop.wait()
        finally:
            forwarder.cancel()
    finally:
        bus.disconnect()


class _Portal:
    """The calls to the portal. Each request returns its result in the `Response` signal."""

    def __init__(self, bus: MessageBus):
        self._bus = bus
        self._tokens = 0
        self._pending: dict[str, asyncio.Future] = {}
        self._listeners: dict[tuple[str, str], Callable[[str], None]] = {}
        bus.add_message_handler(self._receive)

    async def register(self, app_id: str) -> None:
        await self._call(REGISTRY, "Register", "sa{sv}", [app_id, {}])

    async def create_session(self) -> str:
        options = {"session_handle_token": Variant("s", self._token())}
        results = await self._request("CreateSession", "a{sv}", [], options)
        return results["session_handle"].value

    async def bind(self, session: str, shortcut: str, description: str) -> list[tuple[str, dict]]:
        """The shortcuts the portal has bound, with their `trigger_description` if it gives one."""
        shortcuts = [[shortcut, {"description": Variant("s", description)}]]
        results = await self._request("BindShortcuts", "oa(sa{sv})sa{sv}", [session, shortcuts, ""], {})
        bound = results["shortcuts"].value if "shortcuts" in results else []
        return [(i, {k: v.value for k, v in o.items()}) for i, o in bound]

    async def on_change(self, session: str, shortcut: str, notify: Callable[[str], None]) -> None:
        """`notify("press")` on the shortcut's `Activated` and `notify("release")` on `Deactivated`."""
        self._listeners[(session, shortcut)] = notify
        await self._listen(f"type='signal',interface='{SHORTCUTS}',path='{PATH}'")

    def _token(self) -> str:
        self._tokens += 1
        return f"{APP_ID}{self._tokens}"

    async def _request(self, method: str, signature: str, arguments: list, options: dict) -> dict:
        token = self._token()
        sender = self._bus.unique_name[1:].replace(".", "_")
        request = f"{PATH}/request/{sender}/{token}"
        # Listen before calling: the response can arrive before the handle.
        response = asyncio.get_running_loop().create_future()
        self._pending[request] = response
        await self._listen(f"type='signal',interface='{REQUEST}',path='{request}'")
        await self._call(SHORTCUTS, method, signature, [*arguments, options | {"handle_token": Variant("s", token)}])
        code, results = await response
        if code != 0:
            # 1: the user cancelled it; 2: another reason.
            raise DBusError("org.freedesktop.portal.Error.Failed", f"{method}: respuesta {code}")
        return results

    async def _call(self, interface: str, method: str, signature: str, body: list) -> list:
        message = Message(
            destination=DESTINATION, path=PATH, interface=interface, member=method, signature=signature, body=body
        )
        reply = await self._bus.call(message)
        if reply.message_type is MessageType.ERROR:
            raise DBusError(reply.error_name, " ".join(map(str, reply.body)))
        return reply.body

    async def _listen(self, rule: str) -> None:
        await self._bus.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="AddMatch",
                signature="s",
                body=[rule],
            )
        )

    def _receive(self, message: Message) -> None:
        if message.message_type is not MessageType.SIGNAL:
            return
        if message.interface == REQUEST and message.member == "Response":
            if (response := self._pending.pop(message.path, None)) and not response.done():
                response.set_result(tuple(message.body))
        elif message.interface == SHORTCUTS and message.member in ("Activated", "Deactivated"):
            session, shortcut = message.body[0], message.body[1]
            if notify := self._listeners.get((session, shortcut)):
                notify("press" if message.member == "Activated" else "release")
