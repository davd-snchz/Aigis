"""API HTTP del backend (FastAPI). Escucha solo en local."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pipecat.transports.smallwebrtc.request_handler import (
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)

from aigis import conexion
from aigis.configuracion import Configuracion
from aigis.supervisor import Esperar, Supervisor


def crear_app(configuracion: Configuracion, *, esperar: Esperar = asyncio.sleep) -> FastAPI:
    supervisor = Supervisor(configuracion, esperar=esperar)
    senalizacion = SmallWebRTCRequestHandler()
    conexiones: set[asyncio.Task] = set()

    @asynccontextmanager
    async def ciclo_de_vida(_app):
        yield
        await senalizacion.close()
        await supervisor.cerrar()

    app = FastAPI(title=configuracion.nombre_producto, lifespan=ciclo_de_vida)

    @app.get("/api/estado")
    async def estado() -> dict:
        return {"estado": supervisor.estado, "acepta_voz": supervisor.acepta_voz}

    @app.post("/api/dormir")
    async def dormir() -> dict:
        await supervisor.dormir()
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

    return app
