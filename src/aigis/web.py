"""API HTTP del backend (FastAPI). Escucha solo en local."""

import asyncio

from fastapi import FastAPI
from pipecat.transports.smallwebrtc.request_handler import (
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
    app = FastAPI(title=configuracion.nombre_producto)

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
            tarea = asyncio.create_task(conexion.atender(nueva, supervisor))
            conexiones.add(tarea)
            tarea.add_done_callback(conexiones.discard)

        return await senalizacion.handle_web_request(
            SmallWebRTCRequest.from_dict(peticion), al_conectar
        )

    return app
