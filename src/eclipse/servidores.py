"""Servidores de modelos como procesos hijos: cómo se lanzan, cuándo están listos y cómo se paran.

La línea de comandos sale de la subsección `servidor` de cada puerto más unos
flags fijos en el código por `tipo`. Los puertos con `tipo = "falso"` no lanzan nada.
"""

import asyncio
import base64
import ctypes
import os
import signal
from dataclasses import dataclass

import httpx

from eclipse import thresholds
from eclipse.configuracion import (
    Configuracion,
    LlmOpenai,
    Persona,
    PuertoConServidor,
    SttParakeet,
    TtsQwentts,
)

ConServidor = LlmOpenai | SttParakeet | TtsQwentts
"""La configuración de un puerto con un servidor de modelos de verdad (no `falso`)."""

VOZ_PERSONA = "persona"
"""Nombre con el que se registra en tts-server la voz clonada de la Persona."""

INTERVALO_DE_SONDEO_S = 0.1
"""Cada cuánto se pregunta a un servidor si ya está listo mientras carga el modelo."""


@dataclass(frozen=True)
class Lanzamiento:
    """Lo necesario para lanzar un servidor y saber cuándo está listo."""

    nombre: PuertoConServidor
    argv: list[str]
    entorno: dict[str, str]
    url: str
    salud: tuple[str, ...]
    """Rutas que deben responder 200 para darlo por listo."""


def lanzamientos(configuracion: Configuracion) -> list[Lanzamiento]:
    """Los servidores que hay que lanzar para Despertar, uno por puerto de modelo real."""
    return [
        _lanzamiento(nombre, puerto)
        for nombre in PuertoConServidor
        if isinstance(puerto := getattr(configuracion, nombre), ConServidor)
    ]


LLAMA_FIJOS = [
    "-ngl", "99", "-fa", "on", "--jinja",
    "--reasoning", "off", "--reasoning-budget", "0", "--reasoning-format", "deepseek",
]  # fmt: skip
"""Flags de llama-server que no se configuran: todas las capas en la GPU y sin razonamiento.

El contexto (`-c`) sale de `[llm].contexto`, el mismo límite que usa el recorte del historial."""

# `dispositivo` traducido a cada servidor. Con dos dispositivos Vulkan (la dGPU y
# la iGPU) hay que fijar `Vulkan0`; si no, llama.cpp reparte capas con la iGPU.
LLAMA_DISPOSITIVO = {"vulkan": ["-dev", "Vulkan0"], "cpu": ["-dev", "none"]}
PARAKEET_DISPOSITIVO = {"vulkan": "Vulkan0", "cpu": "cpu"}  # entorno PARAKEET_DEVICE
QWENTTS_DISPOSITIVO = {"vulkan": "Vulkan0", "cpu": "CPU"}  # entorno GGML_BACKEND


def _lanzamiento(nombre: PuertoConServidor, puerto: ConServidor) -> Lanzamiento:
    servidor = puerto.servidor
    escucha = ["--host", puerto.url.host, "--port", str(puerto.url.port)]
    match puerto:
        case LlmOpenai():
            argv = ["-m", str(servidor.modelo), *escucha, "-c", str(puerto.contexto), *LLAMA_FIJOS]
            argv += LLAMA_DISPOSITIVO[servidor.dispositivo]
            entorno = {}
            salud = ("/health", "/v1/models")
        case SttParakeet():
            argv = ["--model", str(servidor.modelo), *escucha]
            entorno = {"PARAKEET_DEVICE": PARAKEET_DISPOSITIVO[servidor.dispositivo]}
            salud = ("/health",)  # parakeet-server no tiene /v1/models
        case TtsQwentts():
            argv = ["--model", str(servidor.modelo), "--codec", str(servidor.codec), *escucha]
            entorno = {"GGML_BACKEND": QWENTTS_DISPOSITIVO[servidor.dispositivo]}
            salud = ("/health", "/v1/models")
    return Lanzamiento(
        nombre=nombre,
        argv=[str(servidor.binario), *argv, *servidor.args_extra],
        entorno=entorno | servidor.entorno,
        url=str(puerto.url).rstrip("/"),
        salud=salud,
    )


class Proceso:
    """Un servidor de modelos lanzado como proceso hijo del backend."""

    def __init__(self, lanzamiento: Lanzamiento, proceso: asyncio.subprocess.Process):
        self.lanzamiento = lanzamiento
        self._proceso = proceso

    @classmethod
    async def lanzar(cls, lanzamiento: Lanzamiento) -> "Proceso":
        proceso = await asyncio.create_subprocess_exec(
            *lanzamiento.argv,
            env=os.environ | lanzamiento.entorno,
            stdin=asyncio.subprocess.DEVNULL,
            preexec_fn=_morir_con_el_backend,
        )
        return cls(lanzamiento, proceso)

    async def esperar_listo(self) -> None:
        """Vuelve cuando todas sus rutas de salud responden 200."""
        async with httpx.AsyncClient(base_url=self.lanzamiento.url, timeout=2) as cliente:
            for ruta in self.lanzamiento.salud:
                while not await _responde(cliente, ruta):
                    await asyncio.sleep(INTERVALO_DE_SONDEO_S)

    async def esperar_fin(self) -> int:
        """Vuelve cuando el proceso termina, con su código de salida."""
        return await self._proceso.wait()

    @property
    def terminado(self) -> bool:
        return self._proceso.returncode is not None

    def matar(self) -> None:
        """SIGKILL sin más: para un servidor colgado, que quizá no atienda a SIGTERM."""
        if self._proceso.returncode is None:
            self._proceso.kill()

    async def parar(self, esperar) -> None:
        """SIGTERM y, si no ha terminado a los 5 s (medidos con `esperar`), SIGKILL."""
        if self._proceso.returncode is None:
            self._proceso.terminate()
        terminado = asyncio.ensure_future(self._proceso.wait())
        plazo = asyncio.ensure_future(esperar(thresholds.ESPERA_ENTRE_SIGTERM_Y_SIGKILL_S))
        await asyncio.wait({terminado, plazo}, return_when=asyncio.FIRST_COMPLETED)
        plazo.cancel()
        if not terminado.done():
            self._proceso.kill()
        await terminado


_PR_SET_PDEATHSIG = 1

_prctl = ctypes.CDLL(None, use_errno=True).prctl
"""Resuelto aquí, en el padre: en el hijo de un `fork` de un proceso con hilos solo
se puede llamar a lo que no toma locks, y `dlopen` los toma (podría bloquearse)."""


def _morir_con_el_backend() -> None:
    """En el hijo, antes de `exec`: si el backend muere (incluso por SIGKILL), el
    kernel le manda SIGKILL al servidor. Así no quedan huérfanos ocupando VRAM.

    Ojo: Linux lo dispara al morir el *hilo* que lanzó el hijo; hay que lanzarlos
    desde el hilo del bucle de eventos, que vive tanto como el backend."""
    padre = os.getppid()
    _prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)
    if os.getppid() != padre:  # el backend murió antes del prctl
        os._exit(1)


async def _responde(cliente: httpx.AsyncClient, ruta: str) -> bool:
    try:
        return (await cliente.get(ruta)).status_code == 200
    except httpx.TransportError:
        return False


async def registrar_voz(tts: TtsQwentts, persona: Persona) -> None:
    """Registra en tts-server la voz de la Persona. El registro vive solo en su memoria."""
    voz = {
        "name": VOZ_PERSONA,
        "ref_text": persona.transcripcion_referencia.read_text().strip(),
        "wav_b64": base64.b64encode(persona.audio_referencia.read_bytes()).decode(),
    }
    async with httpx.AsyncClient(base_url=str(tts.url), timeout=60) as cliente:
        respuesta = await cliente.post("/v1/audio/voices", json=voz)
    respuesta.raise_for_status()
