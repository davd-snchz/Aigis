"""El Agente delegado `claude`: el Claude Agent SDK con API key.

Cada encargo es una sesión nueva y aislada del SDK (`query`). `ANTHROPIC_API_KEY`
llega al CLI del SDK desde el entorno del backend.
"""

from claude_agent_sdk import ClaudeAgentOptions, ResultError, ResultMessage, query

from aigis import configuracion as cfg
from aigis.delegacion import Resultado


INSTRUCCIONES = (
    "Trabajas solo: nadie va a contestar preguntas ni a aprobar nada a mitad de la tarea. "
    "Si te falta información o una herramienta para terminar, no preguntes: termina y "
    "di en tu respuesta final qué has hecho y qué te ha faltado. Responde en español."
)
"""Se añaden al system prompt de Claude Code: el agente nunca se queda esperando al usuario."""


class AgenteClaude:
    """El puerto `AgenteDelegado` sobre `claude_agent_sdk.query`.

    Llegar al límite de turnos o de presupuesto, o cualquier error del SDK que
    acabe en un `result` fallido, es un Resultado fallido con el motivo.
    Cancelar la tarea de asyncio cierra el CLI del SDK. `consultar` sustituye a
    `query` en los tests.
    """

    def __init__(self, config: cfg.AgenteClaude, *, consultar=query):
        self._config = config
        self._consultar = consultar

    async def ejecutar(self, encargo: str) -> Resultado:
        final: ResultMessage | None = None
        try:
            async for mensaje in self._consultar(prompt=encargo, options=self._opciones()):
                if isinstance(mensaje, ResultMessage):
                    final = mensaje
        except ResultError as error:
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

    def _opciones(self) -> ClaudeAgentOptions:
        herramientas = self._config.herramientas_permitidas
        return ClaudeAgentOptions(
            max_turns=self._config.max_turns,
            max_budget_usd=self._config.max_budget_usd,
            # `tools` son las que existen; `allowed_tools`, las que se usan sin pedir permiso.
            tools=list(herramientas),
            allowed_tools=list(herramientas),
            # Sin nadie delante: lo no aprobado se deniega sin preguntar.
            permission_mode="dontAsk",
            # Aislado de los settings, hooks, CLAUDE.md y MCP del usuario, que podrían volver a preguntar.
            setting_sources=[],
            strict_mcp_config=True,
            system_prompt={"type": "preset", "preset": "claude_code", "append": INSTRUCCIONES},
        )
