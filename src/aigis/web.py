"""API HTTP del backend (FastAPI). Escucha solo en local.

Sirve también el build del cliente web en el mismo origen, sin CORS.
"""

import asyncio
import json
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from loguru import logger
from fastapi.staticfiles import StaticFiles
from pipecat.transports.smallwebrtc.request_handler import (
    ConnectionMode,
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)

from aigis import conexion
from aigis.configuracion import Configuracion
from aigis.delegacion import GestorDeDelegaciones, crear_agente_delegado, nombre_del_agente
from aigis.supervisor import Esperar, Supervisor


CLIENTE = Path(__file__).resolve().parents[2] / "cliente" / "dist"
"""El build del cliente (`npm run build` en `cliente/`)."""


def crear_app(
    configuracion: Configuracion,
    *,
    esperar: Esperar = asyncio.sleep,
    ahora: Callable[[], float] = time.monotonic,
    cliente: Path | None = None,
) -> FastAPI:
    supervisor = Supervisor(configuracion, esperar=esperar, ahora=ahora)
    # Las Delegaciones son del proceso: siguen sin conexión y con el asistente Dormido.
    delegaciones = GestorDeDelegaciones(
        crear_agente_delegado(configuracion.agente_delegado),
        nombre_del_agente=nombre_del_agente(configuracion.agente_delegado),
    )
    conversacion = conexion.Conversacion(supervisor, configuracion, delegaciones)
    # MULTIPLE: con SINGLE, Pipecat rechaza la conexión nueva (400) en vez de sustituir a la anterior.
    senalizacion = SmallWebRTCRequestHandler(connection_mode=ConnectionMode.MULTIPLE)
    conexiones: set[asyncio.Task] = set()

    @asynccontextmanager
    async def ciclo_de_vida(_app):
        yield
        await senalizacion.close()
        await supervisor.cerrar()
        await delegaciones.cerrar()

    app = FastAPI(title=configuracion.nombre_producto, lifespan=ciclo_de_vida)
    app.state.supervisor = supervisor
    app.state.conversacion = conversacion
    app.state.delegaciones = delegaciones

    @app.get("/api/estado")
    async def estado() -> dict:
        return {
            "estado": supervisor.estado,
            "motivo": supervisor.cambio.motivo,
            "acepta_voz": supervisor.acepta_voz,
        }

    @app.get("/api/delegaciones")
    async def lista_de_delegaciones() -> dict:
        """Las Delegaciones de este arranque: la app da por canceladas las en curso de otro."""
        return delegaciones.para_la_app()

    @app.post("/api/dormir")
    async def dormir() -> dict:
        await supervisor.dormir()
        return {"estado": supervisor.estado}

    @app.post("/api/reintentar")
    async def reintentar() -> dict:
        supervisor.reintentar()
        return {"estado": supervisor.estado}

    @app.post("/api/pulsar")
    async def pulsar() -> dict:
        """La tecla global de push-to-talk (`ptt press`): actúa sobre el Dispositivo activo."""
        return {"dispositivo_activo": await conversacion.pulsar()}

    @app.post("/api/soltar")
    async def soltar() -> dict:
        """La tecla global de push-to-talk (`ptt release`)."""
        return {"dispositivo_activo": await conversacion.soltar()}

    @app.post("/api/offer")
    async def offer(peticion: dict) -> dict:
        async def al_conectar(nueva):
            tarea = asyncio.create_task(conversacion.atender(nueva))
            conexiones.add(tarea)
            tarea.add_done_callback(conexiones.discard)

        return await senalizacion.handle_web_request(
            SmallWebRTCRequest.from_dict(peticion), al_conectar
        )

    @app.patch("/api/offer")
    async def candidatos_ice(peticion: dict) -> dict:
        """Trickle ICE: el cliente manda sus candidatos según los descubre."""
        await senalizacion.handle_patch_request(
            SmallWebRTCPatchRequest(
                pc_id=peticion["pc_id"],
                candidates=[IceCandidate(**c) for c in peticion.get("candidates", [])],
            )
        )
        return {"estado": "ok"}

    cliente = cliente or CLIENTE

    @app.get("/manifest.webmanifest")
    async def manifest() -> JSONResponse:
        """El manifest de la PWA que genera el build, con el nombre del producto.

        Así el rebranding solo cambia `nombre_producto`, sin volver a compilar el cliente.
        """
        fichero = cliente / "manifest.webmanifest"
        datos = json.loads(fichero.read_text()) if fichero.is_file() else {}
        datos["name"] = datos["short_name"] = configuracion.nombre_producto
        return JSONResponse(datos, media_type="application/manifest+json")

    # Lo último: las rutas de la API van antes que los ficheros del cliente.
    if cliente.is_dir():
        app.mount("/", StaticFiles(directory=cliente, html=True), name="cliente")
    else:
        logger.warning(f"No está el build del cliente en {cliente}: `npm run build` en cliente/")

    return app
