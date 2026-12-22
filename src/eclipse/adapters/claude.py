"""The `claude` Delegated agent: the Claude Agent SDK, with the subscription or an API key.

Each brief is a new, isolated SDK session (`query`). The credential reaches the
SDK's CLI from the backend's environment, which the CLI inherits.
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

from eclipse import config as cfg
from eclipse.delegacion import Resultado


INSTRUCTIONS = (
    "Trabajas solo: nadie va a contestar preguntas ni a aprobar nada a mitad de la tarea. "
    "Si te falta información o una herramienta para terminar, no preguntes: termina y "
    "di en tu respuesta final qué has hecho y qué te ha faltado. Responde en español."
)
"""Appended to Claude Code's system prompt: the agent never waits for the user."""


class ClaudeAgent:
    """The `DelegatedAgent` port over `claude_agent_sdk.query`.

    Reaching the turn or budget limit, exhausting the subscription's usage
    limit, or any SDK error that ends in a failed `result`, is a failed Result
    with the reason.
    Cancelling the asyncio task closes the SDK's CLI.
    """

    name = "Claude"

    def __init__(self, config: cfg.ClaudeAgent):
        self._config = config

    async def run(self, brief: str) -> Resultado:
        final: ResultMessage | None = None
        limit_reached = False
        try:
            async for message in query(prompt=brief, options=self._options()):
                if isinstance(message, ResultMessage):
                    final = message
                limit_reached |= _is_limit_reached(message)
        except ResultError as error:
            if limit_reached and self._config.credential == "subscription":
                return Resultado(ok=False, texto="Se ha agotado el límite de tu suscripción de Claude.")
            return self._failure(error)
        if final is None:
            return Resultado(ok=False, texto="Ha fallado: la sesión de Claude terminó sin resultado")
        return Resultado(ok=True, texto=final.result or "")

    def _failure(self, error: ResultError) -> Resultado:
        match error.subtype:
            case "error_max_turns":
                reason = (
                    f"Se ha quedado sin turnos: ha llegado al límite de "
                    f"{self._config.max_turns} sin terminar."
                )
            case "error_max_budget_usd":
                dollars = f"{self._config.max_budget_usd:g}".replace(".", ",")
                reason = (
                    f"Se ha quedado sin presupuesto: ha llegado al límite de "
                    f"{dollars} dólares sin terminar."
                )
            case _:
                # What explains the most, in the SDK's own order: `errors`, `result`, `subtype`.
                explanation = "; ".join(error.errors) or (error.result or "").strip() or error.subtype
                reason = f"Ha fallado: {explanation}"
        return Resultado(ok=False, texto=reason)

    def _without_the_other_credential(self) -> dict[str, str]:
        """Empties, in the CLI, the variable of the credential not chosen.

        The CLI inherits the backend's environment and `env` can only override it,
        not remove variables. With both set, `ANTHROPIC_API_KEY` beats the token;
        empty, the CLI treats it as absent.
        """
        return {
            variable: ""
            for credential, variable in cfg.CREDENTIAL_VARIABLE.items()
            if credential != self._config.credential
        }

    def _options(self) -> ClaudeAgentOptions:
        rules = self._config.allowed_tools
        return ClaudeAgentOptions(
            env=self._without_the_other_credential(),
            # From the user's home: «my code folder» is found without giving the path.
            cwd=Path.home(),
            max_turns=self._config.max_turns,
            max_budget_usd=self._config.max_budget_usd,
            # `tools` are the ones that exist, by name; `allowed_tools`, the rules of what is
            # used without asking for permission (e.g. `Bash(journalctl:*)`: Bash only for journalctl).
            tools=_tool_names(rules),
            allowed_tools=list(rules),
            # Nobody in front: whatever is not approved is denied without asking.
            permission_mode="dontAsk",
            # Isolated from the user's settings, hooks, CLAUDE.md and MCP, which could ask again.
            setting_sources=[],
            strict_mcp_config=True,
            system_prompt={"type": "preset", "preset": "claude_code", "append": INSTRUCTIONS},
        )


def _is_limit_reached(message: object) -> bool:
    """Whether the CLI says the usage limit rejects the session.

    It says so with a `rate_limit_event` in `rejected` or with an assistant turn
    with `error="rate_limit"`. A `rejected` can continue on extra usage, so it
    only counts if the session ends up failing.
    """
    match message:
        case RateLimitEvent(rate_limit_info=info):
            return info.status == "rejected"
        case AssistantMessage(error=error):
            return error == "rate_limit"
    return False


def _tool_names(rules: list[str]) -> list[str]:
    """`["Read", "Bash(journalctl:*)"]` → `["Read", "Bash"]`, without repeats and in order."""
    return list(dict.fromkeys(rule.split("(", 1)[0] for rule in rules))
