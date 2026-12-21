"""Supervisor de servidores de modelos: Dormido, despertando, despierto y avería."""

import asyncio
from collections.abc import Awaitable, Callable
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


class Supervisor:
    def __init__(self, configuracion: Configuracion, *, esperar: Esperar = asyncio.sleep):
        self._configuracion = configuracion
        self._esperar = esperar
        self.estado = Estado.DORMIDO
        self._procesos: list[servidores.Proceso] = []
        self._conectados = 0
        self._temporizador: asyncio.Task | None = None
        self._despertar: asyncio.Task | None = None
        self._transicion = asyncio.Lock()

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
            self.estado = Estado.DESPERTANDO
            for lanzamiento in servidores.lanzamientos(self._configuracion):
                self._procesos.append(await servidores.Proceso.lanzar(lanzamiento))
            await asyncio.gather(*(p.esperar_listo() for p in self._procesos))
            if isinstance(tts := self._configuracion.tts, TtsQwentts):
                await servidores.registrar_voz(tts, self._configuracion.persona)
            self.estado = Estado.DESPIERTO

    async def dormir(self) -> None:
        """Descarga los servidores de modelos, haya o no Dispositivo activo."""
        if self._despertar is not None:
            self._despertar.cancel()
        async with self._transicion:
            self.estado = Estado.DORMIDO
            procesos, self._procesos = self._procesos, []
            await asyncio.gather(*(p.parar(self._esperar) for p in procesos))
