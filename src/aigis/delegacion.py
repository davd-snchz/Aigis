"""La Delegación: el puerto del Agente delegado y el Gestor de Delegaciones.

El Gestor es un módulo profundo. Hacia fuera solo tiene dos caras:

- las tools del LLM (`instalar`), con las que el asistente encarga trabajo;
- el `Anunciador`, un processor del Bucle de voz que manda a la app los eventos
  de las Delegaciones (`mensaje_de_delegacion`) y, en cada Reposo, dice un
  aviso de la bandeja.

Por dentro lleva los trabajos: tareas de asyncio que viven en el proceso, fuera
de la pipeline y de la conexión. Una Interrupción no las cancela, siguen con el
asistente Dormido y sus avisos esperan a que haya un Dispositivo activo.
"""

import asyncio
import itertools
import re
import unicodedata
import uuid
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
from aigis.umbrales import CARACTERES_DEL_RESULTADO_PARA_EL_LLM, REPOSO_ANTES_DE_UN_AVISO_S

VIGILANCIA_DEL_REPOSO_S = 0.1
"""Cada cuánto mira el Anunciador si lleva bastante Reposo para decir un aviso.

Es la precisión con la que se cumple `REPOSO_ANTES_DE_UN_AVISO_S`.
"""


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
            from aigis.adaptadores.claude import AgenteClaude

            return AgenteClaude(agente)
    assert_never(agente)


def nombre_del_agente(agente: cfg.AgenteDelegado) -> str:
    """Cómo ve la app al Agente delegado de la configuración."""
    match agente:
        case cfg.Falso():
            return "Agente falso"
        case cfg.AgenteClaude():
            return "Claude"
    assert_never(agente)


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
    agente: str = ""
    """El nombre del Agente delegado que la lleva."""
    estado: Estado = Estado.EN_CURSO
    fin: datetime | None = None
    resultado: Resultado | None = None
    anunciada: bool = False
    """Su aviso ya salió de la bandeja (aunque luego se interrumpiera)."""
    arranque: str = ""
    """El arranque del backend que la lleva: si la app ve otro, sabe que esta se perdió."""

    def a_dict(self, ahora: datetime) -> dict:
        """Tal como la ve la app en el instante `ahora` (del reloj del backend).

        `segundos_en_curso` es lo que lleva trabajando: la app cuenta desde ahí con
        su propio reloj, sin restar marcas de dos máquinas. Si ya no está en curso, `None`.
        """
        en_curso = (
            (ahora - self.inicio).total_seconds() if self.estado is Estado.EN_CURSO else None
        )
        return {
            "id": self.id,
            "descripcion": self.descripcion,
            "encargo": self.encargo,
            "agente": self.agente,
            "estado": self.estado.value,
            "inicio": self.inicio.isoformat(),
            "fin": self.fin.isoformat() if self.fin else None,
            "segundos_en_curso": en_curso,
            "resultado": (
                {"ok": self.resultado.ok, "texto": self.resultado.texto}
                if self.resultado
                else None
            ),
            "anunciada": self.anunciada,
            "arranque": self.arranque,
        }


ALTA = "alta"
CAMBIO_DE_ESTADO = "estado"
ANUNCIADA = "anunciada"
"""Los eventos de una Delegación hacia la app."""


def mensaje_de_delegacion(evento: str, delegacion: Delegacion, ahora: datetime) -> dict:
    """El `server-message` RTVI con un evento de una Delegación y cómo queda tras él.

    `alta` al encargarla; `estado` al terminar, fallar o cancelarse, con el
    Resultado completo; `anunciada` cuando su aviso sale de la bandeja.
    """
    return {"tipo": "delegacion", "evento": evento, "delegacion": delegacion.a_dict(ahora)}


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

ESTADO_TAREAS = FunctionSchema(
    name="estado_tareas",
    description=(
        "Dice cómo van las tareas encargadas a Claude: las que siguen en curso y desde cuándo,"
        " y las que han terminado o fallado, con su resultado."
    ),
    properties={},
    required=[],
)

CANCELAR_TAREA = FunctionSchema(
    name="cancelar_tarea",
    description=(
        "Cancela una tarea encargada a Claude que sigue en curso. Úsala solo si el usuario lo"
        " pide explícitamente."
    ),
    properties={
        "tarea": {
            "type": "string",
            "description": "La descripción de la tarea, tal como la dijo el usuario, o su id.",
        },
    },
    required=["tarea"],
)


class GestorDeDelegaciones:
    """Lleva las Delegaciones del proceso. Uno por backend, no por conexión."""

    def __init__(
        self,
        agente: AgenteDelegado,
        *,
        nombre_del_agente: str = "Agente delegado",
        ahora: Callable[[], datetime] | None = None,
    ):
        self._agente = agente
        self._nombre_del_agente = nombre_del_agente
        self._arranque = uuid.uuid4().hex
        """Este arranque del backend: las Delegaciones no sobreviven a un reinicio."""
        self._ahora = ahora or (lambda: datetime.now().astimezone())
        self._ids = itertools.count(1)
        self._delegaciones: dict[str, Delegacion] = {}
        self._trabajos: dict[str, asyncio.Task] = {}
        """Los trabajos en curso, por id de su Delegación."""
        self._bandeja: deque[Delegacion] = deque()
        """Los avisos pendientes de anunciar, en orden de llegada."""
        self._suscriptores: list[Callable[[dict], None]] = []

    def instalar(self, llm: LLMService, contexto: LLMContext) -> None:
        """Ofrece al LLM las tools de la Delegación."""
        contexto.set_tools(ToolsSchema(standard_tools=[DELEGAR_TAREA, ESTADO_TAREAS, CANCELAR_TAREA]))
        llm.register_function(DELEGAR_TAREA.name, self._delegar_tarea)
        llm.register_function(ESTADO_TAREAS.name, self._estado_tareas)
        llm.register_function(CANCELAR_TAREA.name, self._cancelar_tarea)

    def anunciador(self, acepta_voz: Callable[[], bool]) -> "Anunciador":
        """El processor que anuncia los avisos en el Bucle de voz de una conexión.

        Va justo detrás del processor que manda el estado del asistente al cliente.
        `acepta_voz` dice si el asistente puede hablar (no está Dormido ni despertando).
        """
        return Anunciador(self, acepta_voz)

    def para_la_app(self) -> dict:
        """Las Delegaciones de este arranque del backend, tal como las ve la app."""
        return {
            "arranque": self._arranque,
            "delegaciones": [d.a_dict(self._ahora()) for d in self._delegaciones.values()],
        }

    def suscribir(self, al_ocurrir: Callable[[dict], None]) -> Callable[[], None]:
        """Llama a `al_ocurrir(mensaje)` con cada evento de Delegación. Devuelve cómo darse de baja."""
        self._suscriptores.append(al_ocurrir)
        return lambda: self._suscriptores.remove(al_ocurrir)

    def mensajes_hasta_ahora(self) -> list[dict]:
        """Los eventos que han llevado cada Delegación hasta como está, en orden.

        Para un dispositivo que se acaba de conectar: con ellos ve las
        Delegaciones igual que si hubiera estado conectado desde el principio.
        Cada uno lleva la Delegación tal como está ahora.
        """
        mensajes, ahora = [], self._ahora()
        for delegacion in self._delegaciones.values():
            mensajes.append(mensaje_de_delegacion(ALTA, delegacion, ahora))
            if delegacion.estado is not Estado.EN_CURSO:
                mensajes.append(mensaje_de_delegacion(CAMBIO_DE_ESTADO, delegacion, ahora))
            if delegacion.anunciada:
                mensajes.append(mensaje_de_delegacion(ANUNCIADA, delegacion, ahora))
        return mensajes

    def _avisar(self, evento: str, delegacion: Delegacion) -> None:
        mensaje = mensaje_de_delegacion(evento, delegacion, self._ahora())
        for al_ocurrir in list(self._suscriptores):
            al_ocurrir(mensaje)

    async def cerrar(self) -> None:
        """Cancela los trabajos en curso (al parar el backend)."""
        trabajos = list(self._trabajos.values())
        for trabajo in trabajos:
            trabajo.cancel()
        await asyncio.gather(*trabajos, return_exceptions=True)

    async def _delegar_tarea(self, params: FunctionCallParams) -> None:
        delegacion = self._delegar(
            descripcion=str(params.arguments.get("descripcion", "")),
            encargo=str(params.arguments.get("encargo", "")),
        )
        await params.result_callback({"id": delegacion.id, "estado": delegacion.estado})

    async def _estado_tareas(self, params: FunctionCallParams) -> None:
        await params.result_callback(
            {"tareas": [self._para_el_llm(d) for d in self._delegaciones.values()]}
        )

    def _para_el_llm(self, delegacion: Delegacion) -> dict:
        """Una Delegación tal como la lee el LLM para contestar «¿cómo va…?»."""
        tarea = {
            "id": delegacion.id,
            "descripcion": delegacion.descripcion,
            "estado": delegacion.estado.value,
        }
        if delegacion.estado is Estado.EN_CURSO:
            tarea["inicio"] = delegacion.inicio.astimezone().strftime("%H:%M")
            tarea["minutos_en_curso"] = int((self._ahora() - delegacion.inicio).total_seconds() // 60)
        elif delegacion.resultado:
            tarea["resultado"] = _para_leer_el_llm(delegacion.resultado.texto)
        return tarea

    async def _cancelar_tarea(self, params: FunctionCallParams) -> None:
        tarea = str(params.arguments.get("tarea", ""))
        delegacion = self._buscar_en_curso(tarea)
        if delegacion is None:
            en_curso = [self._para_el_llm(d) for d in self._en_curso()]
            await params.result_callback(
                {"error": f"Ninguna tarea en curso encaja con «{tarea}».", "en_curso": en_curso}
            )
            return
        trabajo = self._trabajos[delegacion.id]
        trabajo.cancel()
        await asyncio.gather(trabajo, return_exceptions=True)
        await params.result_callback(
            {"id": delegacion.id, "descripcion": delegacion.descripcion, "estado": delegacion.estado}
        )

    def _en_curso(self) -> list[Delegacion]:
        return [
            d
            for d in self._delegaciones.values()
            if d.estado is Estado.EN_CURSO and d.id in self._trabajos
        ]

    def _buscar_en_curso(self, tarea: str) -> Delegacion | None:
        """La Delegación en curso a la que se refiere `tarea`: su id o palabras de su descripción.

        Si dos encajan igual de bien, no elige ninguna: cancelar la que no es no tiene arreglo.
        """
        en_curso = self._en_curso()
        if por_id := [d for d in en_curso if d.id == tarea.strip()]:
            return por_id[0]
        buscadas = _palabras_con_significado(tarea)
        coincidencias = {
            d.id: len(buscadas & _palabras_con_significado(d.descripcion)) for d in en_curso
        }
        mejor = max(coincidencias.values(), default=0)
        candidatas = [d for d in en_curso if mejor and coincidencias[d.id] == mejor]
        return candidatas[0] if len(candidatas) == 1 else None

    def _delegar(self, *, descripcion: str, encargo: str) -> Delegacion:
        delegacion = Delegacion(
            id=str(next(self._ids)),
            descripcion=descripcion,
            encargo=encargo,
            inicio=self._ahora(),
            agente=self._nombre_del_agente,
            arranque=self._arranque,
        )
        self._delegaciones[delegacion.id] = delegacion
        # Una tarea propia, no de la pipeline: ni la Interrupción ni la desconexión la cancelan.
        trabajo = asyncio.create_task(self._trabajar(delegacion))
        self._trabajos[delegacion.id] = trabajo
        trabajo.add_done_callback(lambda _: self._trabajos.pop(delegacion.id, None))
        logger.info(f"Delegación {delegacion.id} ({descripcion}): {encargo}")
        self._avisar(ALTA, delegacion)
        return delegacion

    async def _trabajar(self, delegacion: Delegacion) -> None:
        try:
            resultado = await self._agente.ejecutar(delegacion.encargo)
        except asyncio.CancelledError:
            delegacion.estado, delegacion.fin = Estado.CANCELADA, self._ahora()
            self._avisar(CAMBIO_DE_ESTADO, delegacion)
            raise
        except Exception as error:  # el Agente delegado no debe tumbar el backend
            logger.exception(f"Delegación {delegacion.id}: el Agente delegado ha fallado")
            resultado = Resultado(ok=False, texto=str(error) or type(error).__name__)
        delegacion.resultado = resultado
        delegacion.estado = Estado.TERMINADA if resultado.ok else Estado.FALLIDA
        delegacion.fin = self._ahora()
        logger.info(f"Delegación {delegacion.id}: {delegacion.estado}")
        self._avisar(CAMBIO_DE_ESTADO, delegacion)
        self._bandeja.append(delegacion)

    def _siguiente_aviso(self) -> Delegacion | None:
        """Saca el aviso más antiguo de la bandeja: desde ya cuenta como entregado."""
        if not self._bandeja:
            return None
        delegacion = self._bandeja.popleft()
        delegacion.anunciada = True
        self._avisar(ANUNCIADA, delegacion)
        return delegacion


def _palabras_con_significado(texto: str) -> set[str]:
    """Las palabras de un texto, sin mayúsculas ni tildes y sin las vacías («lo de los»)."""
    sin_tildes = unicodedata.normalize("NFKD", texto.casefold())
    sin_tildes = "".join(c for c in sin_tildes if not unicodedata.combining(c))
    return set(re.findall(r"\w+", sin_tildes)) - _PALABRAS_VACIAS


_PALABRAS_VACIAS = set(
    "a al con de del el en esa ese eso esta este esto la las lo los mi mis para por que su sus"
    " tarea tareas tu tus un una unos unas y".split()
)


RECORTADO = " […recortado: el resto está en la app]"


def _para_leer_el_llm(texto: str) -> str:
    """El Resultado tal como lo lee el LLM: solo el principio, si es largo.

    Un Resultado largo no cabría en el contexto, y el recorte del historial
    nunca descarta el Turno más reciente, que es justo el que lo lleva.
    """
    if len(texto) <= CARACTERES_DEL_RESULTADO_PARA_EL_LLM:
        return texto
    return texto[:CARACTERES_DEL_RESULTADO_PARA_EL_LLM].rstrip() + RECORTADO


def mensaje_de_aviso(delegacion: Delegacion) -> dict:
    """El mensaje que pide al LLM anunciar el Resultado de una Delegación.

    El LLM redacta el resumen hablado a partir del Resultado completo.
    """
    resultado = delegacion.resultado
    assert resultado is not None
    texto = _para_leer_el_llm(resultado.texto)
    if resultado.ok:
        desenlace = f"Ha terminado. Resultado:\n{texto}"
    else:
        desenlace = f"Ha fallado. Motivo: {texto}"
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
        self._eventos: asyncio.Queue[dict] = asyncio.Queue()
        self._reenvio: asyncio.Task | None = None
        self._darse_de_baja: Callable[[], None] | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        match frame:
            case StartFrame():
                self._reposo_desde = self._ahora()
                self._vigilante = self.create_task(self._vigilar())
                self._reenvio = self.create_task(self._reenviar_eventos())
                self._darse_de_baja = self._gestor.suscribir(self._eventos.put_nowait)
            case EndFrame() | CancelFrame():
                if self._darse_de_baja:
                    self._darse_de_baja()
                for tarea in (self._vigilante, self._reenvio):
                    if tarea:
                        await self.cancel_task(tarea)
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
            await asyncio.sleep(VIGILANCIA_DEL_REPOSO_S)
            if self._en_reposo() and (aviso := self._gestor._siguiente_aviso()):
                self._reposo_desde = None
                await self.push_frame(
                    LLMMessagesAppendFrame(messages=[mensaje_de_aviso(aviso)], run_llm=True),
                    FrameDirection.UPSTREAM,
                )

    async def _reenviar_eventos(self):
        while True:
            mensaje = await self._eventos.get()
            await self.push_frame(RTVIServerMessageFrame(data=mensaje))

    def _en_reposo(self) -> bool:
        return (
            self._reposo_desde is not None
            and self._ahora() - self._reposo_desde >= REPOSO_ANTES_DE_UN_AVISO_S
            and self._acepta_voz()
        )
