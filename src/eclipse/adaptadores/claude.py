"""El Agente delegado `claude`: el Claude Agent SDK, con la suscripción o con API key.

Cada encargo es una sesión nueva y aislada del SDK (`query`). La credencial llega
al CLI del SDK desde el entorno del backend, que el CLI hereda.
"""

from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    RateLimitEvent,
    ResultError,
    ResultMessage,
    query,
)

from eclipse import configuracion as cfg
from eclipse.delegacion import Resultado


INSTRUCCIONES = (
    "Trabajas solo: nadie va a contestar preguntas ni a aprobar nada a mitad de la tarea. "
    "Si te falta información o una herramienta para terminar, no preguntes: termina y "
    "di en tu respuesta final qué has hecho y qué te ha faltado. Responde en español."
)
"""Se añaden al system prompt de Claude Code: el agente nunca se queda esperando al usuario."""


class AgenteClaude:
    """El puerto `AgenteDelegado` sobre `claude_agent_sdk.query`.

    Llegar al límite de turnos o de presupuesto, agotar el límite de uso de la
    suscripción, o cualquier error del SDK que acabe en un `result` fallido, es un
    Resultado fallido con el motivo.
    Cancelar la tarea de asyncio cierra el CLI del SDK.
    """

    nombre = "Claude"

    def __init__(self, config: cfg.AgenteClaude):
        self._config = config

    async def ejecutar(self, encargo: str) -> Resultado:
        final: ResultMessage | None = None
        limite_agotado = False
        try:
            async for mensaje in query(prompt=encargo, options=self._opciones()):
                if isinstance(mensaje, ResultMessage):
                    final = mensaje
                limite_agotado |= _es_limite_agotado(mensaje)
        except ResultError as error:
            if limite_agotado and self._config.credencial == "suscripcion":
                return Resultado(ok=False, texto="Se ha agotado el límite de tu suscripción de Claude.")
            return self._fallo(error)
        if final is None:
            return Resultado(ok=False, texto="Ha fallado: la sesión de Claude terminó sin resultado")
        return Resultado(ok=True, texto=final.result or "")

    def _fallo(self, error: ResultError) -> Resultado:
        match error.subtype:
            case "error_max_turns":
                motivo = (
                    f"Se ha quedado sin turnos: ha llegado al límite de "
                    f"{self._config.max_turns} sin terminar."
                )
            case "error_max_budget_usd":
                dolares = f"{self._config.max_budget_usd:g}".replace(".", ",")
                motivo = (
                    f"Se ha quedado sin presupuesto: ha llegado al límite de "
                    f"{dolares} dólares sin terminar."
                )
            case _:
                # Lo que más explica, en el orden del propio SDK: `errors`, `result`, `subtype`.
                explicacion = "; ".join(error.errors) or (error.result or "").strip() or error.subtype
                motivo = f"Ha fallado: {explicacion}"
        return Resultado(ok=False, texto=motivo)

    def _sin_la_otra_credencial(self) -> dict[str, str]:
        """Vacía en el CLI la variable de la credencial no elegida.

        El CLI hereda el entorno del backend y `env` solo puede pisarlo, no quitar
        variables. Con las dos puestas, `ANTHROPIC_API_KEY` gana al token; vacía,
        el CLI la trata como ausente.
        """
        return {
            variable: ""
            for credencial, variable in cfg.VARIABLE_DE_LA_CREDENCIAL.items()
            if credencial != self._config.credencial
        }

    def _opciones(self) -> ClaudeAgentOptions:
        reglas = self._config.herramientas_permitidas
        return ClaudeAgentOptions(
            env=self._sin_la_otra_credencial(),
            # Desde el home del usuario: «mi carpeta de código» se encuentra sin dar la ruta.
            cwd=Path.home(),
            max_turns=self._config.max_turns,
            max_budget_usd=self._config.max_budget_usd,
            # `tools` son las que existen, por su nombre; `allowed_tools`, las reglas de lo que
            # se usa sin pedir permiso (p. ej. `Bash(journalctl:*)`: Bash solo para journalctl).
            tools=_nombres_de_herramienta(reglas),
            allowed_tools=list(reglas),
            # Sin nadie delante: lo no aprobado se deniega sin preguntar.
            permission_mode="dontAsk",
            # Aislado de los settings, hooks, CLAUDE.md y MCP del usuario, que podrían volver a preguntar.
            setting_sources=[],
            strict_mcp_config=True,
            system_prompt={"type": "preset", "preset": "claude_code", "append": INSTRUCCIONES},
        )


def _es_limite_agotado(mensaje: object) -> bool:
    """Si el CLI dice que el límite de uso rechaza la sesión.

    Lo dice con un `rate_limit_event` en `rejected` o con un turno del asistente
    con `error="rate_limit"`. Un `rejected` puede seguir con el uso extra, así que
    solo cuenta si la sesión acaba fallando.
    """
    match mensaje:
        case RateLimitEvent(rate_limit_info=info):
            return info.status == "rejected"
        case AssistantMessage(error=error):
            return error == "rate_limit"
    return False


def _nombres_de_herramienta(reglas: list[str]) -> list[str]:
    """`["Read", "Bash(journalctl:*)"]` → `["Read", "Bash"]`, sin repetir y en orden."""
    return list(dict.fromkeys(regla.split("(", 1)[0] for regla in reglas))
