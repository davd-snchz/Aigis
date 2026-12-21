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
        async for mensaje in self._consultar(prompt=encargo, options=ClaudeAgentOptions()):
            if isinstance(mensaje, ResultMessage):
                final = mensaje
        return Resultado(ok=True, texto=final.result)
