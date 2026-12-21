"""El Agente delegado `claude`: el Claude Agent SDK con API key.

Cada encargo es una sesión nueva y aislada del SDK (`query`). `ANTHROPIC_API_KEY`
llega al CLI del SDK desde el entorno del backend.
"""

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

from aigis import configuracion as cfg
from aigis.delegacion import Resultado


class AgenteClaude:
    def __init__(self, config: cfg.AgenteClaude, *, consultar=query):
        self._config = config
        self._consultar = consultar

    async def ejecutar(self, encargo: str) -> Resultado:
        final: ResultMessage | None = None
        async for mensaje in self._consultar(prompt=encargo, options=self._opciones()):
            if isinstance(mensaje, ResultMessage):
                final = mensaje
        return Resultado(ok=True, texto=final.result)

    def _opciones(self) -> ClaudeAgentOptions:
        herramientas = self._config.herramientas_permitidas
        return ClaudeAgentOptions(
            max_turns=self._config.max_turns,
            max_budget_usd=self._config.max_budget_usd,
            # `tools` son las que existen; `allowed_tools`, las que se usan sin pedir permiso.
            tools=list(herramientas),
            allowed_tools=list(herramientas),
        )
