"""Un portal XDG GlobalShortcuts de mentira en un bus de sesión privado.

Sigue la interfaz documentada en `org.freedesktop.portal.GlobalShortcuts.xml`,
`org.freedesktop.portal.Request.xml` y `org.freedesktop.host.portal.Registry.xml`
(xdg-desktop-portal): cada método devuelve el handle de su petición y el
resultado llega después, en la señal `Response` de esa petición. El test decide
cuándo se activa y se desactiva un atajo, como haría el compositor.
"""

import asyncio
import os
import shutil
import subprocess
from contextlib import asynccontextmanager

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

DESTINO = "org.freedesktop.portal.Desktop"
RUTA = "/org/freedesktop/portal/desktop"
ATAJOS = "org.freedesktop.portal.GlobalShortcuts"
REGISTRO = "org.freedesktop.host.portal.Registry"
PETICION = "org.freedesktop.portal.Request"


@asynccontextmanager
async def bus_privado():
    """Un `dbus-daemon` de sesión propio: devuelve su dirección."""
    if shutil.which("dbus-daemon") is None:
        import pytest

        pytest.skip("hace falta dbus-daemon")
    demonio = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        direccion = (await asyncio.to_thread(demonio.stdout.readline)).strip()
        yield direccion
    finally:
        demonio.terminate()
        demonio.wait()


class PortalFalso:
    def __init__(self, direccion: str):
        self._direccion = direccion
        self._bus: MessageBus | None = None
        self.app_id: str | None = None
        """El que ha registrado el cliente con `Registry.Register`, si lo ha hecho."""
        self.atajos: list[tuple[str, dict]] = []
        """Los atajos vinculados con `BindShortcuts`, con sus opciones ya sin `Variant`."""
        self.sesion: str | None = None
        self._sesiones = 0

    async def arrancar(self) -> "PortalFalso":
        self._bus = await MessageBus(bus_address=self._direccion).connect()
        self._bus.add_message_handler(self._atender)
        await self._bus.request_name(DESTINO)
        return self

    async def cerrar(self) -> None:
        self._bus.disconnect()

    def _atender(self, mensaje: Message):
        if mensaje.message_type is not MessageType.METHOD_CALL or mensaje.path != RUTA:
            return None
        remitente = mensaje.sender[1:].replace(".", "_")
        match (mensaje.interface, mensaje.member):
            case (r, "Register") if r == REGISTRO:
                self.app_id = mensaje.body[0]
                return Message.new_method_return(mensaje)
            case (a, "CreateSession") if a == ATAJOS:
                opciones = mensaje.body[0]
                self._sesiones += 1
                token = opciones.get("session_handle_token", Variant("s", f"s{self._sesiones}")).value
                self.sesion = f"{RUTA}/session/{remitente}/{token}"
                return self._responder(
                    mensaje, remitente, opciones, {"session_handle": Variant("s", self.sesion)}
                )
            case (a, "BindShortcuts") if a == ATAJOS:
                sesion, atajos, _ventana, opciones = mensaje.body
                self.atajos = [(i, {k: v.value for k, v in o.items()}) for i, o in atajos]
                vinculados = [
                    [i, {"description": o["description"], "trigger_description": Variant("s", "F13")}]
                    for i, o in atajos
                ]
                return self._responder(
                    mensaje, remitente, opciones, {"shortcuts": Variant("a(sa{sv})", vinculados)}
                )
        return None

    def _responder(self, mensaje, remitente, opciones, resultados) -> Message:
        token = opciones["handle_token"].value
        peticion = f"{RUTA}/request/{remitente}/{token}"

        async def responder():
            # Como el portal de verdad: el resultado llega después de devolver el handle.
            await asyncio.sleep(0.01)
            await self._bus.send(
                Message.new_signal(peticion, PETICION, "Response", "ua{sv}", [0, resultados])
            )

        asyncio.get_running_loop().create_task(responder())
        return Message.new_method_return(mensaje, "o", [peticion])

    async def activar(self, atajo: str) -> None:
        await self._emitir("Activated", atajo)

    async def desactivar(self, atajo: str) -> None:
        await self._emitir("Deactivated", atajo)

    async def _emitir(self, senal: str, atajo: str) -> None:
        await self._bus.send(
            Message.new_signal(RUTA, ATAJOS, senal, "osta{sv}", [self.sesion, atajo, 0, {}])
        )
