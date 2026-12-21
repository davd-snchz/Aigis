"""Recorte del contexto: el historial cabe siempre en el contexto del LLM.

El historial es el contexto de Pipecat (`LLMContext`). Antes de cada petición al
LLM se descartan los Turnos más antiguos hasta que el system prompt, el historial
y la reserva para la respuesta caben en los tokens de contexto del LLM.
"""

import json
import math
from functools import partial

from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema

from pipecat.frames.frames import Frame, LLMContextFrame
from pipecat.processors.aggregators.llm_context import LLMContextMessage
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame

from aigis.umbrales import CARACTERES_POR_TOKEN, RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA


def tokens_estimados(mensajes: list[LLMContextMessage]) -> int:
    """Tokens que ocupan los mensajes, estimados por lo largo de su JSON.

    Cuenta el texto, los roles, las tool calls y la estructura de cada mensaje.
    """
    return sum(
        math.ceil(len(json.dumps(m, ensure_ascii=False, default=str)) / CARACTERES_POR_TOKEN)
        for m in mensajes
    )


class RecorteDelContexto(FrameProcessor):
    """Va justo antes del LLM y recorta el historial que le llega.

    Descarta Turnos enteros, empezando por los más antiguos. El system prompt no
    está en el historial (lo añade el LLM), pero cuenta para el límite, y
    también las definiciones de las tools. El Turno más reciente no se descarta
    nunca: sin él no hay nada que responder.
    """

    def __init__(self, *, system_prompt: str, contexto: int):
        super().__init__()
        system = {"role": "system", "content": system_prompt}
        self._presupuesto = (
            contexto - RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA - tokens_estimados([system])
        )

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            presupuesto = self._presupuesto - _tokens_de_las_tools(frame.context.tools)
            frame.context.transform_messages(partial(_recortar, presupuesto=presupuesto))
        await self.push_frame(frame, direction)


def _recortar(mensajes: list[LLMContextMessage], *, presupuesto: int) -> list[LLMContextMessage]:
    bloques = _por_turnos(mensajes)
    while len(bloques) > 1 and tokens_estimados(_juntar(bloques)) > presupuesto:
        bloques.pop(0)
    return _juntar(bloques)


def _tokens_de_las_tools(tools: object) -> int:
    """Tokens de las definiciones de las tools, que van en cada petición."""
    if not isinstance(tools, ToolsSchema):
        return 0
    return tokens_estimados(
        [{"type": "function", "function": t.to_default_dict()} for t in tools.standard_tools]
    )


class UnionDeTurnos(FrameProcessor):
    """Va antes del LLM y funde en uno los Turnos del usuario seguidos.

    Si el usuario interrumpe mientras el asistente piensa, la respuesta se
    descarta sin rastro y el historial queda con dos Turnos del usuario seguidos:
    lo nuevo completa lo anterior, así que se envían como un único mensaje.
    """

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            antes = len(frame.context.get_messages())
            frame.context.transform_messages(unir_turnos_del_usuario)
            mensajes = frame.context.get_messages()
            if len(mensajes) < antes:
                await self.push_frame(
                    RTVIServerMessageFrame(data=mensaje_de_union(mensajes[-1]["content"]))
                )
        await self.push_frame(frame, direction)


def mensaje_de_union(texto: str) -> dict:
    """El `server-message` RTVI que avisa de una Unión de Turnos, con el Turno ya unido.

    La app funde el último Turno del usuario con el anterior y marca la unión con «+».
    """
    return {"tipo": "union", "texto": texto}


def unir_turnos_del_usuario(mensajes: list[LLMContextMessage]) -> list[LLMContextMessage]:
    unidos: list[LLMContextMessage] = []
    for mensaje in mensajes:
        if unidos and _es_texto_del_usuario(mensaje) and _es_texto_del_usuario(unidos[-1]):
            anterior = unidos[-1]["content"].rstrip()
            unidos[-1] = {"role": "user", "content": f"{anterior} {mensaje['content'].lstrip()}"}
        else:
            unidos.append(mensaje)
    return unidos


def _es_texto_del_usuario(mensaje: LLMContextMessage) -> bool:
    return (
        isinstance(mensaje, dict)
        and mensaje.get("role") == "user"
        and isinstance(mensaje.get("content"), str)
    )


def _por_turnos(mensajes: list[LLMContextMessage]) -> list[list[LLMContextMessage]]:
    """Agrupa el historial en bloques que empiezan en un Turno del usuario.

    Cada bloque lleva el Turno del usuario y todo lo que vino después hasta el
    siguiente: la respuesta del asistente, sus tool calls y los resultados.
    Descartar bloques enteros no deja nunca un Turno partido ni una tool call sin
    su resultado, y el historial que queda empieza siempre por el usuario.
    """
    bloques: list[list[LLMContextMessage]] = []
    for mensaje in mensajes:
        if not bloques or (isinstance(mensaje, dict) and mensaje.get("role") == "user"):
            bloques.append([])
        bloques[-1].append(mensaje)
    return bloques


def _juntar(bloques: list[list[LLMContextMessage]]) -> list[LLMContextMessage]:
    return [mensaje for bloque in bloques for mensaje in bloque]
