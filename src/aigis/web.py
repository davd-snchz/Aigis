"""API HTTP del backend (FastAPI). Escucha solo en local.

Sirve también el build del cliente web en el mismo origen, sin CORS.
"""

import asyncio
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from loguru import logger
from fastapi.staticfiles import StaticFiles
from pipecat.transports.smallwebrtc.request_handler import (
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)

from aigis import conexion
from aigis.configuracion import Configuracion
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
    senalizacion = SmallWebRTCRequestHandler()
    conexiones: set[asyncio.Task] = set()

    @asynccontextmanager
    async def ciclo_de_vida(_app):
        yield
        await senalizacion.close()
        await supervisor.cerrar()

    app = FastAPI(title=configuracion.nombre_producto, lifespan=ciclo_de_vida)
    app.state.supervisor = supervisor

    @app.get("/api/estado")
    async def estado() -> dict:
        return {
            "estado": supervisor.estado,
            "motivo": supervisor.cambio.motivo,
            "acepta_voz": supervisor.acepta_voz,
        }

    @app.post("/api/dormir")
    async def dormir() -> dict:
        await supervisor.dormir()
        return {"estado": supervisor.estado}

    @app.post("/api/reintentar")
    async def reintentar() -> dict:
        supervisor.reintentar()
        return {"estado": supervisor.estado}

    @app.post("/api/offer")
    async def offer(peticion: dict) -> dict:
        async def al_conectar(nueva):
            tarea = asyncio.create_task(conexion.atender(nueva, supervisor, configuracion))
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

    # Lo último: las rutas de la API van antes que los ficheros del cliente.
    cliente = cliente or CLIENTE
    if cliente.is_dir():
        app.mount("/", StaticFiles(directory=cliente, html=True), name="cliente")
    else:
        logger.warning(f"No está el build del cliente en {cliente}: `npm run build` en cliente/")

    return app
