"""El demonio de la tecla global: registra la tecla con el portal XDG GlobalShortcuts.

Costura 2: el backend en marcha, un dispositivo conectado, un portal de mentira
en un bus de sesión privado y el demonio como proceso (`eclipse tecla-global`).
"""

import asyncio
import signal
import subprocess
import sys

from tests.backend.cli import entorno_sin_secretos
from tests.backend.backend import backend_en_marcha, esperar_hasta
from tests.backend.portal_falso import PortalFalso, bus_privado
from tests.backend.test_tecla_global import en_reposo


def lanzar_demonio(instalacion, direccion: str) -> subprocess.Popen:
    entorno = entorno_sin_secretos()
    entorno["DBUS_SESSION_BUS_ADDRESS"] = direccion
    return subprocess.Popen(
        [sys.executable, "-m", "eclipse", "--config", str(instalacion.raiz / "config.toml"), "tecla-global"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=entorno,
    )


async def test_la_tecla_del_portal_produce_un_turno_en_el_dispositivo_activo(instalacion):
    instalacion.crear_fichero("control/llama-server.respuesta", "Hola.")
    async with bus_privado() as direccion, backend_en_marcha(instalacion) as backend:
        portal = await PortalFalso(direccion).arrancar()
        pc = await en_reposo(backend)
        instalacion.crear_fichero("control/parakeet-server.texto", "qué hora es")
        demonio = lanzar_demonio(instalacion, direccion)
        try:
            await esperar_hasta(lambda: portal.atajos or demonio.poll() is not None)
            [(atajo, opciones)] = portal.atajos

            await portal.activar(atajo)
            await esperar_hasta(lambda: pc.estados()[-1:] == ["escuchando"])
            await portal.desactivar(atajo)
            await esperar_hasta(lambda: len(instalacion.registro("chat")) == 1)

            demonio.send_signal(signal.SIGTERM)
            codigo = await asyncio.to_thread(demonio.wait, 5)
        finally:
            if demonio.poll() is None:
                demonio.kill()
            salida = demonio.stdout.read()
            await portal.cerrar()

    assert codigo == 0, salida
    assert opciones["description"]
    assert portal.app_id
