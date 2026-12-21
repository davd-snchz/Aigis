"""El backend en marcha dentro del test, con el tiempo en manos del test.

Se monta con la misma fábrica que `aigis servir` (`aigis.web.crear_app`) y se le
habla como lo haría el cliente: HTTP para los endpoints y WebRTC para conectar
un dispositivo. Los servidores de modelos son los falsos de la instalación.
"""

import asyncio
import heapq
import itertools
import json
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
import uvicorn
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from aigis.configuracion import cargar
from aigis.supervisor import Supervisor
from aigis.web import crear_app


class RelojFalso:
    """Sustituye a `asyncio.sleep` en los temporizadores del dominio."""

    def __init__(self):
        self.ahora = 0.0
        self._esperas: list[tuple[float, int, asyncio.Future]] = []
        self._orden = itertools.count()

    async def esperar(self, segundos: float) -> None:
        futuro = asyncio.get_running_loop().create_future()
        heapq.heappush(self._esperas, (self.ahora + segundos, next(self._orden), futuro))
        await futuro

    def avanzar(self, segundos: float) -> None:
        self.ahora += segundos
        while self._esperas and self._esperas[0][0] <= self.ahora:
            _, _, futuro = heapq.heappop(self._esperas)
            if not futuro.done():
                futuro.set_result(None)

    def hay_esperas(self) -> bool:
        return any(not futuro.done() for _, _, futuro in self._esperas)


async def esperar_hasta(condicion: Callable[[], bool], plazo_s: float = 10) -> None:
    """Espera en tiempo real a que algo que pasa en otro proceso se cumpla."""
    limite = time.monotonic() + plazo_s
    while not condicion():
        if time.monotonic() > limite:
            raise AssertionError(f"no se cumplió en {plazo_s} s: {condicion.__doc__ or condicion}")
        await asyncio.sleep(0.02)


def vivo(pid: int) -> bool:
    """El proceso existe y no es un zombi."""
    try:
        with open(f"/proc/{pid}/status") as status:
            return not any(l.startswith("State:") and "Z" in l.split()[1] for l in status)
    except FileNotFoundError:
        return False


class Dispositivo:
    """Un cliente WebRTC mínimo: conecta, escucha los mensajes RTVI y se desconecta."""

    def __init__(self, url_base: str):
        self.url_base = url_base
        self.mensajes: list[dict] = []
        # Sin STUN: por defecto aiortc pregunta a uno público y tarda 5 s sin red.
        self._pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))

    async def conectar(self) -> "Dispositivo":
        canal = self._pc.createDataChannel("rtvi")
        canal.on("message", lambda m: self.mensajes.append(json.loads(m)))
        self._pc.addTransceiver("audio", direction="sendrecv")
        await self._pc.setLocalDescription(await self._pc.createOffer())
        async with httpx.AsyncClient(base_url=self.url_base) as cliente:
            respuesta = await cliente.post(
                "/api/offer", json={"sdp": self._pc.localDescription.sdp, "type": "offer"}
            )
        respuesta.raise_for_status()
        respuesta = respuesta.json()
        await self._pc.setRemoteDescription(
            RTCSessionDescription(sdp=respuesta["sdp"], type=respuesta["type"])
        )
        return self

    async def desconectar(self) -> None:
        await self._pc.close()

    def estados(self) -> list[str]:
        """Los estados del asistente que han llegado por RTVI, en orden."""
        return [
            m["data"]["estado"]
            for m in self.mensajes
            if m.get("type") == "server-message" and m["data"].get("tipo") == "estado"
        ]


class Backend:
    supervisor: Supervisor
    """El del backend, para lo que en producción le dice el Bucle de voz (no el cliente)."""

    def __init__(self, url_base: str, reloj: RelojFalso):
        self.url_base = url_base
        self.reloj = reloj
        self.http = httpx.AsyncClient(base_url=url_base)
        self._dispositivos: list[Dispositivo] = []

    async def estado(self) -> dict:
        respuesta = await self.http.get("/api/estado")
        respuesta.raise_for_status()
        return respuesta.json()

    async def esperar_estado(self, estado: str, plazo_s: float = 10) -> None:
        limite = time.monotonic() + plazo_s
        while (actual := (await self.estado())["estado"]) != estado:
            if time.monotonic() > limite:
                raise AssertionError(f"el estado sigue en {actual!r}, se esperaba {estado!r}")
            await asyncio.sleep(0.02)

    async def conectar_dispositivo(self) -> Dispositivo:
        dispositivo = await Dispositivo(self.url_base).conectar()
        self._dispositivos.append(dispositivo)
        return dispositivo

    async def cerrar(self) -> None:
        for dispositivo in self._dispositivos:
            await dispositivo.desconectar()
        await self.http.aclose()


@asynccontextmanager
async def backend_en_marcha(instalacion, reloj: RelojFalso | None = None) -> AsyncIterator[Backend]:
    reloj = reloj or RelojFalso()
    instalacion.con_puertos_libres()
    instalacion.config["agente_delegado"] = {"tipo": "falso"}
    configuracion = cargar(instalacion.escribir_config())
    app = crear_app(configuracion, esperar=reloj.esperar, ahora=lambda: reloj.ahora)
    servidor = uvicorn.Server(
        uvicorn.Config(
            app,
            host=configuracion.web.host,
            port=configuracion.web.puerto,
            log_level="warning",
        )
    )
    tarea = asyncio.create_task(servidor.serve())
    await esperar_hasta(lambda: servidor.started or tarea.done())
    backend = Backend(f"http://{configuracion.web.host}:{configuracion.web.puerto}", reloj)
    backend.supervisor = app.state.supervisor
    try:
        yield backend
    finally:
        await backend.cerrar()
        # Que el apagado no se quede esperando un SIGKILL del reloj falso.
        servidor.should_exit = True
        while not tarea.done():
            reloj.avanzar(60)
            await asyncio.sleep(0.02)
        await tarea
        for pid in {e["pid"] for e in instalacion.registro("arranque")}:
            if vivo(pid):
                os.kill(pid, 9)
