"""El backend en marcha dentro del test, con el tiempo en manos del test.

Se monta con la misma fábrica que `eclipse servir` (`eclipse.web.crear_app`) y se le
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
from aiortc.mediastreams import AudioStreamTrack, MediaStreamError

from eclipse.configuracion import cargar
from eclipse.supervisor import Supervisor
from eclipse.web import crear_app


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
    """Un cliente WebRTC mínimo, como la app: micro (silencio), mensajes RTVI y altavoz."""

    def __init__(self, url_base: str):
        self.url_base = url_base
        self.mensajes: list[dict] = []
        self.muestras_con_sonido = 0
        """Muestras no nulas que han llegado por la pista de audio del asistente."""
        # Sin STUN: por defecto aiortc pregunta a uno público y tarda 5 s sin red.
        self._pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self._canal = None
        self._ids = itertools.count(1)
        self._altavoz: asyncio.Task | None = None

    async def conectar(self) -> "Dispositivo":
        self._canal = canal = self._pc.createDataChannel("rtvi")
        canal.on("message", lambda m: self.mensajes.append(json.loads(m)))
        canal.on("open", lambda: self._mandar("client-ready", {"version": "1.2.0", "about": {}}))
        self._pc.addTrack(AudioStreamTrack())
        self._pc.on("track", self._escuchar)
        await self._pc.setLocalDescription(await self._pc.createOffer())
        async with httpx.AsyncClient(base_url=self.url_base) as cliente:
            respuesta = await cliente.post(
                "/api/offer", json={"sdp": self._pc.localDescription.sdp, "type": "offer"}
            )
        respuesta.raise_for_status()
        respuesta = respuesta.json()
        self.pc_id = respuesta["pc_id"]
        await self._pc.setRemoteDescription(
            RTCSessionDescription(sdp=respuesta["sdp"], type=respuesta["type"])
        )
        return self

    async def desconectar(self) -> None:
        if self._altavoz:
            self._altavoz.cancel()
        await self._pc.close()

    def conexion_cerrada(self) -> bool:
        """El backend ha cerrado la conexión (o se ha cerrado desde aquí)."""
        return self._pc.connectionState in ("closed", "failed")

    def _mandar(self, tipo: str, datos: dict) -> None:
        mensaje = {"label": "rtvi-ai", "type": tipo, "id": str(next(self._ids)), "data": datos}
        self._canal.send(json.dumps(mensaje))

    def mensaje_cliente(self, tipo: str, datos: dict | None = None) -> None:
        """Un `client-message` RTVI, como los que manda la app."""
        self._mandar("client-message", {"t": tipo, "d": datos or {}})

    def pulsar(self) -> None:
        self.mensaje_cliente("pulsar")

    def soltar(self) -> None:
        self.mensaje_cliente("soltar")

    def mensajes_rtvi(self, tipo: str) -> list:
        """El campo `data` de los mensajes RTVI de un tipo."""
        return [m.get("data") for m in self.mensajes if m.get("type") == tipo]

    def _escuchar(self, pista) -> None:
        if pista.kind == "audio":
            self._altavoz = asyncio.create_task(self._reproducir(pista))

    async def _reproducir(self, pista) -> None:
        try:
            while True:
                trama = await pista.recv()
                self.muestras_con_sonido += int((trama.to_ndarray() != 0).sum())
        except MediaStreamError:
            pass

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
async def backend_en_marcha(
    instalacion, reloj: RelojFalso | None = None, cliente=None
) -> AsyncIterator[Backend]:
    reloj = reloj or RelojFalso()
    instalacion.con_puertos_libres()
    instalacion.config["agente_delegado"] = {"tipo": "falso"}
    configuracion = cargar(instalacion.escribir_config())
    app = crear_app(configuracion, esperar=reloj.esperar, ahora=lambda: reloj.ahora, cliente=cliente)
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
    except BaseException:
        await _apagar(backend, servidor, tarea)
        _matar_huerfanos(instalacion)
        raise
    await _apagar(backend, servidor, tarea)
    # El backend apagado no deja servidores de modelos vivos.
    huerfanos = _matar_huerfanos(instalacion)
    assert not huerfanos, f"servidores de modelos vivos tras apagar el backend: {huerfanos}"


async def _apagar(backend: Backend, servidor: uvicorn.Server, tarea: asyncio.Task) -> None:
    await backend.cerrar()
    # Que el apagado no se quede esperando un SIGKILL del reloj falso.
    servidor.should_exit = True
    while not tarea.done():
        backend.reloj.avanzar(60)
        await asyncio.sleep(0.02)
    await tarea


def _matar_huerfanos(instalacion) -> list[int]:
    """Mata los servidores falsos que sigan vivos (para no dejarlos tras el test) y los devuelve."""
    huerfanos = sorted(
        pid for pid in {e["pid"] for e in instalacion.registro("arranque")} if vivo(pid)
    )
    for pid in huerfanos:
        os.kill(pid, 9)
    return huerfanos
