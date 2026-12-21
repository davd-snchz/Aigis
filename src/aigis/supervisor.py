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
        self._tareas: set[asyncio.Task] = set()
        self._conectados = 0
        self._temporizador: asyncio.Task | None = None

    @property
    def acepta_voz(self) -> bool:
        return self.estado is Estado.DESPIERTO

    def dispositivo_conectado(self) -> None:
        """Un dispositivo pasa a ser el Dispositivo activo. Si está Dormido, Despierta."""
        self._conectados += 1
        self._cancelar_temporizador()
        if self.estado is Estado.DORMIDO:
            self._en_segundo_plano(self.despertar())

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
        self.estado = Estado.DESPERTANDO
        self._procesos = await asyncio.gather(
            *(servidores.Proceso.lanzar(l) for l in servidores.lanzamientos(self._configuracion))
        )
        await asyncio.gather(*(p.esperar_listo() for p in self._procesos))
        if isinstance(tts := self._configuracion.tts, TtsQwentts):
            await servidores.registrar_voz(tts, self._configuracion.persona)
        self.estado = Estado.DESPIERTO

    async def dormir(self) -> None:
        """Descarga los servidores de modelos, haya o no Dispositivo activo."""
        self.estado = Estado.DORMIDO
        procesos, self._procesos = self._procesos, []
        await asyncio.gather(*(p.parar(self._esperar) for p in procesos))

    def _en_segundo_plano(self, corrutina: Awaitable) -> None:
        tarea = asyncio.ensure_future(corrutina)
        self._tareas.add(tarea)
        tarea.add_done_callback(self._tareas.discard)
