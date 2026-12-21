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
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.llm_service import FunctionCallParams, LLMService

from aigis import configuracion as cfg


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

    def instalar(self, llm: LLMService, contexto: LLMContext) -> None:
        """Ofrece al LLM las tools de la Delegación."""
        contexto.set_tools(ToolsSchema(standard_tools=[DELEGAR_TAREA]))
        llm.register_function(DELEGAR_TAREA.name, self._delegar_tarea)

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
