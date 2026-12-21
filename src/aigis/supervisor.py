"""Supervisor de servidores de modelos: Dormido, despertando, despierto y avería."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from aigis import servidores, umbrales
from aigis.configuracion import Configuracion, TtsQwentts

Esperar = Callable[[float], Awaitable[None]]
"""Cómo espera el supervisor en sus temporizadores. En producción, `asyncio.sleep`."""


class Estado(StrEnum):
    DORMIDO = "dormido"
    DESPERTANDO = "despertando"
    DESPIERTO = "despierto"
    AVERIA = "averia"


@dataclass(frozen=True)
class CambioDeEstado:
    estado: Estado
    motivo: str | None = None
    """Por qué está en avería; en los demás estados, `None`."""


AlCambiarEstado = Callable[[CambioDeEstado], None]


class Supervisor:
    """Lanza, vigila y descarga los servidores de modelos.

    Interfaz para el resto del backend:
    - `dispositivo_conectado()` / `dispositivo_desconectado()`: los llama la conexión
      WebRTC al empezar y acabar;
    - `despertar()` / `dormir()`: pulsar estando Dormido, y el endpoint o el CLI `dormir`;
    - `suscribir(callback)`: cada cambio de estado, para reenviarlo por RTVI;
    - `acepta_voz`: el Bucle de voz descarta la voz mientras sea falso;
    - `cerrar()`: al parar el backend, descarga todo.
    """

    def __init__(self, configuracion: Configuracion, *, esperar: Esperar = asyncio.sleep):
        self._configuracion = configuracion
        self._esperar = esperar
        self._cambio = CambioDeEstado(Estado.DORMIDO)
        self._suscritos: list[AlCambiarEstado] = []
        self._procesos: list[servidores.Proceso] = []
        self._conectados = 0
        self._temporizador: asyncio.Task | None = None
        self._despertar: asyncio.Task | None = None
        self._transicion = asyncio.Lock()

    @property
    def estado(self) -> Estado:
        return self._cambio.estado

    @property
    def cambio(self) -> CambioDeEstado:
        """El último cambio de estado: el estado actual y su motivo."""
        return self._cambio

    def suscribir(self, al_cambiar: AlCambiarEstado) -> Callable[[], None]:
        """Llama a `al_cambiar` en cada cambio de estado. Devuelve cómo darse de baja."""
        self._suscritos.append(al_cambiar)
        return lambda: self._suscritos.remove(al_cambiar)

    def _cambiar(self, estado: Estado, motivo: str | None = None) -> None:
        if self._cambio == (cambio := CambioDeEstado(estado, motivo)):
            return
        self._cambio = cambio
        for al_cambiar in list(self._suscritos):
            al_cambiar(cambio)

    @property
    def acepta_voz(self) -> bool:
        return self.estado is Estado.DESPIERTO

    def dispositivo_conectado(self) -> None:
        """Un dispositivo pasa a ser el Dispositivo activo. Si está Dormido, Despierta."""
        self._conectados += 1
        self._cancelar_temporizador()
        if self.estado is not Estado.DESPIERTO and self._despertar is None:
            self._despertar = asyncio.create_task(self.despertar())
            self._despertar.add_done_callback(self._al_terminar_despertar)

    def _al_terminar_despertar(self, _tarea: asyncio.Task) -> None:
        self._despertar = None

    def dispositivo_desconectado(self) -> None:
        """Se va el Dispositivo activo: si no llega otro en 10 minutos, se duerme."""
        self._conectados = max(0, self._conectados - 1)
        if self._conectados == 0:
            self._cancelar_temporizador()
            self._temporizador = asyncio.create_task(self._dormir_por_inactividad())

    async def _dormir_por_inactividad(self) -> None:
        await self._esperar(umbrales.INACTIVIDAD_HASTA_DORMIR_S)
        self._temporizador = None
        await self.dormir()

    def _cancelar_temporizador(self) -> None:
        if self._temporizador is not None:
            self._temporizador.cancel()
            self._temporizador = None

    async def despertar(self) -> None:
        """Lanza los servidores, espera a que estén listos y registra la voz.

        Despertar y Dormir no se solapan: si hay una descarga en marcha, espera a
        que termine y después Despierta.
        """
        async with self._transicion:
            if self.estado is Estado.DESPIERTO:
                return
            self._cambiar(Estado.DESPERTANDO)
            for lanzamiento in servidores.lanzamientos(self._configuracion):
                self._procesos.append(await servidores.Proceso.lanzar(lanzamiento))
            await asyncio.gather(*(p.esperar_listo() for p in self._procesos))
            if isinstance(tts := self._configuracion.tts, TtsQwentts):
                await servidores.registrar_voz(tts, self._configuracion.persona)
            self._cambiar(Estado.DESPIERTO)

    async def cerrar(self) -> None:
        """Al parar el backend: sin temporizadores y sin servidores de modelos."""
        self._cancelar_temporizador()
        await self.dormir()

    async def dormir(self) -> None:
        """Descarga los servidores de modelos, haya o no Dispositivo activo."""
        if self._despertar is not None:
            self._despertar.cancel()
        async with self._transicion:
            self._cambiar(Estado.DORMIDO)
            procesos, self._procesos = self._procesos, []
            await asyncio.gather(*(p.parar(self._esperar) for p in procesos))
