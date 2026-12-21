"""La Delegación: el puerto del Agente delegado y el Gestor de Delegaciones.

El Gestor es un módulo profundo. Hacia fuera solo tiene dos caras:

- las tools del LLM (`instalar`), con las que el asistente encarga trabajo;
- el `Anunciador`, un processor del Bucle de voz que manda a la app los eventos
  de las Delegaciones y, en cada Reposo, dice un aviso de la bandeja.

Por dentro lleva los trabajos: tareas de asyncio que viven en el proceso, fuera
de la pipeline y de la conexión. Una Interrupción no las cancela, siguen con el
asistente Dormido y sus avisos esperan a que haya un Dispositivo activo.
"""

import asyncio
import itertools
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, assert_never

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMMessagesAppendFrame,
    StartFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.services.llm_service import FunctionCallParams, LLMService

from aigis import configuracion as cfg
from aigis.umbrales import REPOSO_ANTES_DE_UN_AVISO_S


@dataclass(frozen=True)
class Resultado:
    """Lo que devuelve el Agente delegado: si terminó bien y el texto completo para la app.

    Si falló, `texto` dice por qué.
    """

    ok: bool
    texto: str


class AgenteDelegado(Protocol):
    """Puerto del Agente delegado.

    Recibe un encargo y devuelve su Resultado, sin preguntar nada ni dar
    progreso a mitad de camino. Se cancela cancelando la tarea de asyncio.
    """

    async def ejecutar(self, encargo: str) -> Resultado: ...


def crear_agente_delegado(agente: cfg.AgenteDelegado) -> AgenteDelegado:
    """El adaptador del Agente delegado según su `tipo`."""
    match agente:
        case cfg.Falso():
            from aigis.adaptadores.falsos import AgenteDelegadoFalso

            return AgenteDelegadoFalso()
        case cfg.AgenteClaude():
            return _AgenteSinAdaptador(agente.tipo)
    assert_never(agente)


class _AgenteSinAdaptador:
    """Un `tipo` cuyo adaptador aún no existe: cada encargo falla diciéndolo."""

    def __init__(self, tipo: str):
        self._tipo = tipo

    async def ejecutar(self, encargo: str) -> Resultado:
        return Resultado(ok=False, texto=f"el Agente delegado «{self._tipo}» aún no está disponible")


class Estado(StrEnum):
    """El estado de una Delegación, al estilo de MCP Tasks."""

    EN_CURSO = "en_curso"
    TERMINADA = "terminada"
    FALLIDA = "fallida"
    CANCELADA = "cancelada"


@dataclass
class Delegacion:
    id: str
    descripcion: str
    """Corta, para la app y para que el usuario se refiera a ella."""
    encargo: str
    """Tal como se le pasa al Agente delegado: se entiende solo."""
    inicio: datetime
    estado: Estado = Estado.EN_CURSO
    fin: datetime | None = None
    resultado: Resultado | None = None


DELEGAR_TAREA = FunctionSchema(
    name="delegar_tarea",
    description=(
        "Encarga una tarea pesada a Claude, un agente más capaz que trabaja mientras seguís"
        " hablando. Devuelve enseguida; el resultado se anuncia más tarde."
    ),
    properties={
        "descripcion": {
            "type": "string",
            "description": "Descripción corta de la tarea, de tres a seis palabras.",
        },
        "encargo": {
            "type": "string",
            "description": "La tarea completa, con todo el contexto que Claude necesita.",
        },
    },
    required=["descripcion", "encargo"],
)


class GestorDeDelegaciones:
    """Lleva las Delegaciones del proceso. Uno por backend, no por conexión."""

    def __init__(self, agente: AgenteDelegado, *, ahora: Callable[[], datetime] | None = None):
        self._agente = agente
        self._ahora = ahora or (lambda: datetime.now().astimezone())
        self._ids = itertools.count(1)
        self._delegaciones: dict[str, Delegacion] = {}
        self._trabajos: set[asyncio.Task] = set()
        self._bandeja: deque[Delegacion] = deque()
        """Los avisos pendientes de anunciar, en orden de llegada."""

    def instalar(self, llm: LLMService, contexto: LLMContext) -> None:
        """Ofrece al LLM las tools de la Delegación."""
        contexto.set_tools(ToolsSchema(standard_tools=[DELEGAR_TAREA]))
        llm.register_function(DELEGAR_TAREA.name, self._delegar_tarea)

    def anunciador(self, acepta_voz: Callable[[], bool]) -> "Anunciador":
        """El processor que anuncia los avisos en el Bucle de voz de una conexión.

        Va justo detrás del processor que manda el estado del asistente al cliente.
        `acepta_voz` dice si el asistente puede hablar (no está Dormido ni despertando).
        """
        return Anunciador(self, acepta_voz)

    async def cerrar(self) -> None:
        """Cancela los trabajos en curso (al parar el backend)."""
        for trabajo in list(self._trabajos):
            trabajo.cancel()
        await asyncio.gather(*self._trabajos, return_exceptions=True)

    async def _delegar_tarea(self, params: FunctionCallParams) -> None:
        delegacion = self._delegar(
            descripcion=str(params.arguments.get("descripcion", "")),
            encargo=str(params.arguments.get("encargo", "")),
        )
        await params.result_callback({"id": delegacion.id, "estado": delegacion.estado})

    def _delegar(self, *, descripcion: str, encargo: str) -> Delegacion:
        delegacion = Delegacion(
            id=str(next(self._ids)), descripcion=descripcion, encargo=encargo, inicio=self._ahora()
        )
        self._delegaciones[delegacion.id] = delegacion
        # Una tarea propia, no de la pipeline: ni la Interrupción ni la desconexión la cancelan.
        trabajo = asyncio.create_task(self._trabajar(delegacion))
        self._trabajos.add(trabajo)
        trabajo.add_done_callback(self._trabajos.discard)
        logger.info(f"Delegación {delegacion.id} ({descripcion}): {encargo}")
        return delegacion

    async def _trabajar(self, delegacion: Delegacion) -> None:
        try:
            resultado = await self._agente.ejecutar(delegacion.encargo)
        except asyncio.CancelledError:
            delegacion.estado, delegacion.fin = Estado.CANCELADA, self._ahora()
            raise
        except Exception as error:  # el Agente delegado no debe tumbar el backend
            logger.exception(f"Delegación {delegacion.id}: el Agente delegado ha fallado")
            resultado = Resultado(ok=False, texto=str(error) or type(error).__name__)
        delegacion.resultado = resultado
        delegacion.estado = Estado.TERMINADA if resultado.ok else Estado.FALLIDA
        delegacion.fin = self._ahora()
        self._bandeja.append(delegacion)

    def _siguiente_aviso(self) -> Delegacion | None:
        """Saca el aviso más antiguo de la bandeja: desde ya cuenta como entregado."""
        return self._bandeja.popleft() if self._bandeja else None


def mensaje_de_aviso(delegacion: Delegacion) -> dict:
    """El mensaje que pide al LLM anunciar el Resultado de una Delegación.

    El LLM redacta el resumen hablado a partir del Resultado completo.
    """
    resultado = delegacion.resultado
    assert resultado is not None
    if resultado.ok:
        desenlace = f"Ha terminado. Resultado:\n{resultado.texto}"
    else:
        desenlace = f"Ha fallado. Motivo: {resultado.texto}"
    return {
        "role": "developer",
        "content": (
            "Aviso de una Delegación: anúnciaselo ahora al usuario en una o dos frases y dile"
            f" que el detalle está en la app. Encargo: «{delegacion.descripcion}». {desenlace}"
        ),
    }


TIPO_ESTADO = "estado"
REPOSO = "reposo"
"""Los `server-message` de estado del asistente que manda el Bucle de voz."""


class Anunciador(FrameProcessor):
    """Dice los avisos de la bandeja, uno por Reposo, como Turnos del asistente.

    El Reposo lo saca del estado del asistente que pasa hacia el cliente
    (escuchando, pensando, hablando o reposo): ni el usuario habla o tiene el
    control pulsado, ni el asistente piensa o habla. Tiene que durar
    `REPOSO_ANTES_DE_UN_AVISO_S`, para no pisar una respuesta que está a punto
    de empezar (el acuse va justo detrás de la tool) ni al usuario que va a
    contestar. Tras un aviso hace falta otro Reposo para el siguiente.

    Solo existe mientras hay una conexión: sin Dispositivo activo, los avisos esperan.
    """

    def __init__(self, gestor: GestorDeDelegaciones, acepta_voz: Callable[[], bool]):
        super().__init__()
        self._gestor = gestor
        self._acepta_voz = acepta_voz
        self._estado = REPOSO
        self._reposo_desde: float | None = None
        self._vigilante: asyncio.Task | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        match frame:
            case StartFrame():
                self._reposo_desde = self._ahora()
                self._vigilante = self.create_task(self._vigilar())
            case EndFrame() | CancelFrame():
                if self._vigilante:
                    await self.cancel_task(self._vigilante)
            case RTVIServerMessageFrame(data={"tipo": "estado", "estado": estado}):
                self._estado = estado
                self._reposo_desde = self._ahora() if estado == REPOSO else None
            case LLMFullResponseEndFrame() | InterruptionFrame() if (
                self._estado == REPOSO and self._reposo_desde is None
            ):
                # Un aviso que no llegó a decir nada no cambia el estado: el Reposo vuelve a empezar.
                self._reposo_desde = self._ahora()

    def _ahora(self) -> float:
        return asyncio.get_running_loop().time()

    async def _vigilar(self):
        while True:
            await asyncio.sleep(0.1)
            if self._en_reposo() and (aviso := self._gestor._siguiente_aviso()):
                self._reposo_desde = None
                await self.push_frame(
                    LLMMessagesAppendFrame(messages=[mensaje_de_aviso(aviso)], run_llm=True),
                    FrameDirection.UPSTREAM,
                )

    def _en_reposo(self) -> bool:
        return (
            self._reposo_desde is not None
            and self._ahora() - self._reposo_desde >= REPOSO_ANTES_DE_UN_AVISO_S
            and self._acepta_voz()
        )
