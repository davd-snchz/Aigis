"""Supervisor de servidores de modelos: Dormido, despertando, despierto y avería."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

import httpx

from eclipse import servidores, thresholds
from eclipse.configuracion import Configuracion, PuertoConServidor, TtsQwentts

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
    - `reintentar()`: el endpoint de reintentar tras una avería (reconectar también saca de ella);
    - `suscribir(callback)`: cada cambio de estado, para reenviarlo por RTVI;
    - `acepta_voz`: el Bucle de voz descarta la voz mientras sea falso;
    - `servidor_caido(puerto, motivo)`: un adaptador ha dado un timeout (cuenta como caída);
    - `cerrar()`: al parar el backend, descarga todo.
    """

    def __init__(
        self,
        configuracion: Configuracion,
        *,
        esperar: Esperar = asyncio.sleep,
        ahora: Callable[[], float] = time.monotonic,
    ):
        self._configuracion = configuracion
        self._esperar = esperar
        self._ahora = ahora
        self._cambio = CambioDeEstado(Estado.DORMIDO)
        self._suscritos: list[AlCambiarEstado] = []
        self._procesos: dict[PuertoConServidor, servidores.Proceso] = {}
        self._vigilantes: list[asyncio.Task] = []
        self._listos: dict[PuertoConServidor, bool] = {}
        self._voz_pendiente = False
        self._listos_cambiaron = asyncio.Event()
        self._motivos_de_caida: dict[PuertoConServidor, str] = {}
        self._caidas: list[float] = []
        """Cuándo se cayó un servidor, dentro de la ventana."""
        self._conectados = 0
        self._temporizador: asyncio.Task | None = None
        self._despertar: asyncio.Task | None = None
        self._averia: asyncio.Task | None = None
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
        if self.estado is not Estado.DESPIERTO:
            self._empezar_a_despertar()

    def reintentar(self) -> None:
        """El botón de reintentar: si está en avería, vuelve a Despertar."""
        if self.estado is Estado.AVERIA:
            self._empezar_a_despertar()

    def _empezar_a_despertar(self) -> None:
        if self._despertar is None:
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
        await self._esperar(thresholds.INACTIVIDAD_HASTA_DORMIR_S)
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
            if self.estado is Estado.DESPIERTO or self._vigilantes:
                return
            self._cambiar(Estado.DESPERTANDO)
            self._caidas = []
            self._voz_pendiente = isinstance(self._configuracion.tts, TtsQwentts)
            lanzamientos = servidores.lanzamientos(self._configuracion)
            self._listos = {l.nombre: False for l in lanzamientos}
            self._vigilantes = [asyncio.create_task(self._vigilar(l)) for l in lanzamientos]
            self._vigilantes.append(asyncio.create_task(self._completar_despertar()))
            self._listos_cambiaron.set()
        while self.estado is Estado.DESPERTANDO:
            await self._esperar_cambio()

    async def _esperar_cambio(self) -> None:
        cambio = asyncio.get_running_loop().create_future()
        darse_de_baja = self.suscribir(lambda _c: cambio.done() or cambio.set_result(None))
        try:
            await cambio
        finally:
            darse_de_baja()

    async def _vigilar(self, lanzamiento: servidores.Lanzamiento) -> None:
        """Lleva un servidor: lo lanza, espera a que esté listo y lo relanza si se cae."""
        nombre = lanzamiento.nombre
        while True:
            proceso = await servidores.Proceso.lanzar(lanzamiento)
            self._procesos[nombre] = proceso
            fin = asyncio.ensure_future(proceso.esperar_fin())
            listo = asyncio.ensure_future(proceso.esperar_listo())
            try:
                await asyncio.wait(
                    {fin, listo},
                    timeout=thresholds.PLAZO_PARA_ESTAR_LISTO_S,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not fin.done() and not listo.done():
                    # Colgado al cargar: nadie más lo mataría, porque aún no acepta voz.
                    self._motivos_de_caida[nombre] = (
                        f"el servidor del {nombre} no ha estado listo en "
                        f"{thresholds.PLAZO_PARA_ESTAR_LISTO_S:g} s"
                    )
                    proceso.matar()
                elif not fin.done():
                    self._marcar_listo(nombre, True)
                await fin
            finally:
                listo.cancel()
                fin.cancel()
            self._marcar_listo(nombre, False)
            if nombre is PuertoConServidor.TTS:
                self._voz_pendiente = isinstance(self._configuracion.tts, TtsQwentts)
            motivo = self._motivos_de_caida.pop(nombre, None) or (
                f"el servidor del {nombre} ha terminado con el código {fin.result()}"
            )
            if not self._contar_caida():
                # Fuera de los vigilantes: la avería los cancela a todos.
                self._averia = asyncio.create_task(self._averiar(motivo))
                return
            self._cambiar(Estado.DESPERTANDO)
            await self._esperar(thresholds.ESPERA_ANTES_DE_REINICIAR_S * 2 ** (len(self._caidas) - 1))

    def _contar_caida(self) -> bool:
        """Apunta una caída. Falso si con ella se llega a la avería."""
        ahora = self._ahora()
        self._caidas = [t for t in self._caidas if ahora - t < thresholds.VENTANA_DE_CAIDAS_S]
        self._caidas.append(ahora)
        return len(self._caidas) < thresholds.CAIDAS_HASTA_AVERIA

    async def _averiar(self, motivo: str) -> None:
        """Demasiadas caídas: descarga los servidores y se queda en avería."""
        async with self._transicion:
            if self.estado not in (Estado.DESPERTANDO, Estado.DESPIERTO):
                return
            n, minutos = thresholds.CAIDAS_HASTA_AVERIA, thresholds.VENTANA_DE_CAIDAS_S // 60
            self._cambiar(Estado.AVERIA, f"{n} caídas en {minutos} minutos; la última, {motivo}")
            await self._descargar()

    def servidor_caido(self, puerto: PuertoConServidor, motivo: str) -> None:
        """El adaptador de `puerto` ha dado un timeout.

        Cuenta como caída: se mata el servidor (puede estar colgado) y se reinicia
        como si hubiera terminado solo. Si ya está caído o no hay servidor que
        vigilar (Dormido, avería o `tipo = "falso"`), no hace nada.
        """
        proceso = self._procesos.get(puerto)
        if proceso is None or proceso.terminado or not self._listos.get(puerto):
            return
        self._motivos_de_caida[puerto] = motivo
        proceso.matar()

    def _marcar_listo(self, nombre: PuertoConServidor, listo: bool) -> None:
        self._listos[nombre] = listo
        self._listos_cambiaron.set()

    async def _completar_despertar(self) -> None:
        """Cuando todos están listos, registra la voz si hace falta y pasa a despierto."""
        while True:
            await self._listos_cambiaron.wait()
            self._listos_cambiaron.clear()
            if not all(self._listos.values()) or self.estado is not Estado.DESPERTANDO:
                continue
            if self._voz_pendiente and isinstance(tts := self._configuracion.tts, TtsQwentts):
                # Si el TTS se cae mientras tanto, su vigilante lo vuelve a marcar.
                self._voz_pendiente = False
                try:
                    await servidores.registrar_voz(tts, self._configuracion.persona)
                except httpx.HTTPError as error:
                    self._voz_pendiente = True
                    self.servidor_caido(PuertoConServidor.TTS, f"no se pudo registrar la voz: {error!r}")
                    continue
                if not all(self._listos.values()):
                    continue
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
            await self._descargar()

    async def _descargar(self) -> None:
        vigilantes, self._vigilantes = self._vigilantes, []
        for vigilante in vigilantes:
            vigilante.cancel()
        await asyncio.gather(*vigilantes, return_exceptions=True)
        procesos, self._procesos = list(self._procesos.values()), {}
        await asyncio.gather(*(p.parar(self._esperar) for p in procesos))
