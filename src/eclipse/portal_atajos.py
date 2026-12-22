"""El demonio de la tecla global: registra la tecla con el portal XDG GlobalShortcuts.

Es el disparador por defecto en Hyprland, KDE y GNOME: la tecla funciona aunque
la app no tenga el foco. `Activated` es pulsar y `Deactivated` es soltar, y los
dos se reenvían al backend por los endpoints de `eclipse.tecla_global`. En sway,
otros wlroots y X11 no hay portal de atajos: los binds nativos llaman a `ptt`.

D-Bus en Python puro (dbus-fast), sin GLib. Interfaz: los XML del portal en
`/usr/share/dbus-1/interfaces/org.freedesktop.portal.GlobalShortcuts.xml` y
`org.freedesktop.host.portal.Registry.xml` (xdg-desktop-portal).
"""

import asyncio
import signal
from collections.abc import Callable

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.errors import DBusError
from loguru import logger

from eclipse import tecla_global

DESTINO = "org.freedesktop.portal.Desktop"
RUTA = "/org/freedesktop/portal/desktop"
ATAJOS = "org.freedesktop.portal.GlobalShortcuts"
REGISTRO = "org.freedesktop.host.portal.Registry"
PETICION = "org.freedesktop.portal.Request"

APP_ID = __package__
"""Con él se presenta el demonio al portal. En Hyprland, el bind es `global, <APP_ID>:<ATAJO>`."""

ATAJO = "push-to-talk"
"""El id del atajo en la sesión del portal."""

DESCRIPCION = "Mantener pulsado para hablar con el asistente"


class PortalNoDisponible(Exception):
    """No hay portal GlobalShortcuts en el bus de sesión, o ha rechazado el atajo."""


async def demonio(url: str, parar: asyncio.Event | None = None) -> None:
    """Registra la tecla con el portal y la reenvía al backend de `url` hasta `parar` (o SIGTERM).

    Las pulsaciones se reenvían en orden, de una en una: un soltar nunca
    adelanta a su pulsar. Si el backend no está, el fallo solo queda en el log.
    """
    if parar is None:
        parar = asyncio.Event()
        for senal in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(senal, parar.set)

    try:
        bus = await MessageBus().connect()
    except (OSError, ValueError, DBusError) as error:
        raise PortalNoDisponible(f"no hay bus de sesión: {error}") from error
    try:
        portal = _Portal(bus)
        try:
            await portal.registrar(APP_ID)
        except DBusError as error:
            # El portal solo acepta un app id con su `<APP_ID>.desktop` instalado y su Exec en
            # disco. Antes de xdg-desktop-portal 1.19 no hay Registry: el app id sale del cgroup.
            logger.warning(
                f"El portal no acepta el app id {APP_ID!r} ({error.text}): ¿falta "
                f"~/.local/share/applications/{APP_ID}.desktop con la ruta del binario en Exec?"
            )
        pulsaciones: asyncio.Queue[str] = asyncio.Queue()
        try:
            sesion = await portal.crear_sesion()
            await portal.al_cambiar(sesion, ATAJO, pulsaciones.put_nowait)
            vinculados = await portal.vincular(sesion, ATAJO, DESCRIPCION)
        except DBusError as error:
            raise PortalNoDisponible(error.text) from error
        if not vinculados:
            raise PortalNoDisponible("el portal no ha vinculado el atajo")
        logger.info(f"Tecla global registrada en el portal como {APP_ID}:{ATAJO}: {vinculados}")

        async def reenviar():
            while True:
                accion = await pulsaciones.get()
                llamar = tecla_global.pulsar if accion == "pulsar" else tecla_global.soltar
                await asyncio.to_thread(llamar, url)

        reenvio = asyncio.create_task(reenviar())
        try:
            await parar.wait()
        finally:
            reenvio.cancel()
    finally:
        bus.disconnect()


class _Portal:
    """Las llamadas al portal. Cada petición devuelve su resultado en la señal `Response`."""

    def __init__(self, bus: MessageBus):
        self._bus = bus
        self._tokens = 0
        self._esperando: dict[str, asyncio.Future] = {}
        self._avisos: dict[tuple[str, str], Callable[[str], None]] = {}
        bus.add_message_handler(self._recibir)

    async def registrar(self, app_id: str) -> None:
        await self._llamar(REGISTRO, "Register", "sa{sv}", [app_id, {}])

    async def crear_sesion(self) -> str:
        opciones = {"session_handle_token": Variant("s", self._token())}
        resultados = await self._pedir("CreateSession", "a{sv}", [], opciones)
        return resultados["session_handle"].value

    async def vincular(self, sesion: str, atajo: str, descripcion: str) -> list[tuple[str, dict]]:
        """Los atajos que ha vinculado el portal, con su `trigger_description` si la da."""
        atajos = [[atajo, {"description": Variant("s", descripcion)}]]
        resultados = await self._pedir("BindShortcuts", "oa(sa{sv})sa{sv}", [sesion, atajos, ""], {})
        vinculados = resultados["shortcuts"].value if "shortcuts" in resultados else []
        return [(i, {k: v.value for k, v in o.items()}) for i, o in vinculados]

    async def al_cambiar(self, sesion: str, atajo: str, avisar: Callable[[str], None]) -> None:
        """`avisar("pulsar")` en `Activated` del atajo y `avisar("soltar")` en `Deactivated`."""
        self._avisos[(sesion, atajo)] = avisar
        await self._escuchar(f"type='signal',interface='{ATAJOS}',path='{RUTA}'")

    def _token(self) -> str:
        self._tokens += 1
        return f"{APP_ID}{self._tokens}"

    async def _pedir(self, metodo: str, firma: str, argumentos: list, opciones: dict) -> dict:
        token = self._token()
        remitente = self._bus.unique_name[1:].replace(".", "_")
        peticion = f"{RUTA}/request/{remitente}/{token}"
        # Se escucha antes de llamar: la respuesta puede llegar antes que el handle.
        respuesta = asyncio.get_running_loop().create_future()
        self._esperando[peticion] = respuesta
        await self._escuchar(f"type='signal',interface='{PETICION}',path='{peticion}'")
        await self._llamar(ATAJOS, metodo, firma, [*argumentos, opciones | {"handle_token": Variant("s", token)}])
        codigo, resultados = await respuesta
        if codigo != 0:
            # 1: el usuario lo ha cancelado; 2: otro motivo.
            raise DBusError("org.freedesktop.portal.Error.Failed", f"{metodo}: respuesta {codigo}")
        return resultados

    async def _llamar(self, interfaz: str, metodo: str, firma: str, cuerpo: list) -> list:
        mensaje = Message(
            destination=DESTINO, path=RUTA, interface=interfaz, member=metodo, signature=firma, body=cuerpo
        )
        respuesta = await self._bus.call(mensaje)
        if respuesta.message_type is MessageType.ERROR:
            raise DBusError(respuesta.error_name, " ".join(map(str, respuesta.body)))
        return respuesta.body

    async def _escuchar(self, regla: str) -> None:
        await self._bus.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="AddMatch",
                signature="s",
                body=[regla],
            )
        )

    def _recibir(self, mensaje: Message) -> None:
        if mensaje.message_type is not MessageType.SIGNAL:
            return
        if mensaje.interface == PETICION and mensaje.member == "Response":
            if (respuesta := self._esperando.pop(mensaje.path, None)) and not respuesta.done():
                respuesta.set_result(tuple(mensaje.body))
        elif mensaje.interface == ATAJOS and mensaje.member in ("Activated", "Deactivated"):
            sesion, atajo = mensaje.body[0], mensaje.body[1]
            if avisar := self._avisos.get((sesion, atajo)):
                avisar("pulsar" if mensaje.member == "Activated" else "soltar")
