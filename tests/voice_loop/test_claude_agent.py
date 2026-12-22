"""The `claude` Delegated agent inside the Voice loop, end to end.

The Voice loop is built with `[delegated_agent] type = "claude"`, with the same
factory as in production. Only the edge with the outside is replaced: the Claude
Agent SDK's `query`, by a script that delivers the same messages and errors as
the real SDK (its `ResultMessage` and `ResultError` types). Anthropic's API is
not called. What the user sees is observed: the notice the LLM announces and the
Delegation the app receives.
"""

import asyncio
import os

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    RateLimitEvent,
    RateLimitInfo,
    ResultError,
    ResultMessage,
    TextBlock,
)

from eclipse.adapters import claude
from eclipse.adapters.fakes import ToolCall
from tests.voice_loop.seam import Seam

BRIEF = "Revisa los logs del servidor de esta mañana y dime si hay errores."


class ScriptedSdk:
    """Replaces `claude_agent_sdk.query`: delivers `messages` and then raises `error`, if any.

    If `hung`, after the messages it stays working until it is cancelled.
    """

    def __init__(self):
        self.messages: tuple = ()
        self.error: Exception | None = None
        self.hung = False
        self.calls: list[tuple[str, ClaudeAgentOptions]] = []
        self.working = asyncio.Event()
        self.stopped = False

    def script(self, *messages, error: Exception | None = None, hung: bool = False):
        self.messages, self.error, self.hung = messages, error, hung

    async def __call__(self, *, prompt: str, options: ClaudeAgentOptions):
        self.calls.append((prompt, options))
        try:
            for message in self.messages:
                yield message
            if self.error:
                raise self.error
            if self.hung:
                self.working.set()
                await asyncio.Event().wait()
        finally:
            self.stopped = True

    @property
    def options(self) -> ClaudeAgentOptions:
        [(_, options)] = self.calls
        return options


@pytest.fixture
def sdk(monkeypatch) -> ScriptedSdk:
    scripted = ScriptedSdk()
    monkeypatch.setattr(claude, "query", scripted)
    return scripted


@pytest.fixture
async def voice(test_config, monkeypatch, sdk):
    """The Voice loop with the `claude` Delegated agent, limited to 7 turns, 0.5 dollars and `journalctl`."""
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-de-prueba")
    test_config.data["delegated_agent"] = {
        "type": "claude",
        "credential": "subscription",
        "max_turns": 7,
        "max_budget_usd": 0.5,
        "allowed_tools": ["Read", "Grep", "Bash(journalctl:*)"],
    }
    async with Seam(test_config.load()) as seam:
        yield seam
        await seam.delegations.close()


def result(subtype: str = "success", *, is_error: bool = False, **fields) -> ResultMessage:
    """A `ResultMessage` like those the CLI emits when it finishes."""
    return ResultMessage(
        subtype=subtype,
        duration_ms=1000,
        duration_api_ms=800,
        is_error=is_error,
        num_turns=fields.pop("num_turns", 1),
        session_id="sesion",
        **fields,
    )


def end_with_error(
    subtype: str, *, errors: list[str], result_text: str | None = None
) -> tuple[ResultMessage, ResultError]:
    """How the SDK ends a failed session: it delivers the `ResultMessage` and then raises `ResultError`."""
    data = {
        "type": "result",
        "subtype": subtype,
        "is_error": True,
        "errors": errors,
        "result": result_text,
        "session_id": "sesion",
    }
    message = result(subtype, is_error=True, errors=errors, result=result_text)
    return message, ResultError(
        f"Claude Code returned an error result: {'; '.join(errors)}", data=data, exit_code=1
    )


async def _ask_for_task(voice):
    """The user asks for a task; the LLM delegates it to Claude and acknowledges it."""
    voice.stt.script.append("pídele a Claude que revise los logs")
    voice.llm.script += [
        ToolCall("delegar_tarea", {"descripcion": "revisar los logs", "encargo": BRIEF}),
        "Vale, se lo pido a Claude.",
    ]
    await voice.press()
    await voice.release()


def _delegation_events(voice) -> list[dict]:
    return [d for d in voice.client_messages("server-message") if d.get("tipo") == "delegacion"]


async def _result_in_the_app(voice) -> dict:
    """The Delegation's Result as it reaches the app when it finishes."""
    await voice.wait_until(lambda: any(e["evento"] == "estado" for e in _delegation_events(voice)))
    [changed] = [e for e in _delegation_events(voice) if e["evento"] == "estado"]
    return changed["delegacion"]["resultado"]


async def test_a_completed_brief_is_announced_with_claudes_final_text(voice, sdk):
    sdk.script(result(result="Los logs están limpios."))

    await _ask_for_task(voice)
    voice.llm.script.append("Claude dice que los logs están limpios.")

    assert await _result_in_the_app(voice) == {"ok": True, "texto": "Los logs están limpios."}
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Claude dice que los logs están limpios."])
    notice = voice.llm_requests[-1]["messages"][-1]["content"]
    assert "Los logs están limpios." in notice
    [(prompt, _)] = sdk.calls
    assert prompt == BRIEF
    [created, *_] = _delegation_events(voice)
    assert created["delegacion"]["agente"] == "Claude"


async def test_claude_works_with_the_limits_and_tools_of_the_config(voice, sdk):
    sdk.script(result(result="hecho"))

    await _ask_for_task(voice)
    await _result_in_the_app(voice)

    assert sdk.options.max_turns == 7
    assert sdk.options.max_budget_usd == 0.5
    # `tools` (those that exist) carries the name; `allowed_tools` (the approved ones), the rule.
    # In `dontAsk`, any Bash that doesn't match `journalctl` is denied.
    assert sdk.options.tools == ["Read", "Grep", "Bash"]
    assert sdk.options.allowed_tools == ["Read", "Grep", "Bash(journalctl:*)"]


def cli_env(options: ClaudeAgentOptions) -> dict[str, str]:
    """The environment the SDK launches its CLI with: the backend's with `options.env` on top.

    That's how `SubprocessCLITransport.connect` builds it (claude-agent-sdk 0.2.200). The CLI
    treats an empty variable as missing (checked with `claude auth status`).
    """
    return {k: v for k, v in {**os.environ, **options.env}.items() if v}


@pytest.mark.parametrize(
    ("credential", "receives", "does_not_receive"),
    [
        ("subscription", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"),
        ("api_key", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"),
    ],
)
async def test_claude_receives_only_the_chosen_credential_even_if_the_environment_has_both(
    test_config, monkeypatch, sdk, credential, receives, does_not_receive
):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-de-prueba")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    test_config.data["delegated_agent"] = {
        "type": "claude",
        "credential": credential,
        "max_turns": 7,
        "max_budget_usd": 0.5,
        "allowed_tools": ["Read"],
    }
    sdk.script(result(result="hecho"))

    async with Seam(test_config.load()) as voice:
        await _ask_for_task(voice)
        await _result_in_the_app(voice)
        await voice.delegations.close()

    env = cli_env(sdk.options)
    assert env[receives] == os.environ[receives]
    assert does_not_receive not in env


async def test_claude_never_asks_for_permission_or_confirmation_mid_task(voice, sdk):
    sdk.script(result(result="hecho"))

    await _ask_for_task(voice)
    await _result_in_the_app(voice)

    options = sdk.options
    # What isn't approved is denied without asking, and there is nobody to answer.
    assert options.permission_mode == "dontAsk"
    assert options.can_use_tool is None
    assert options.permission_prompt_tool_name is None
    assert "AskUserQuestion" not in options.tools
    # Neither the user's settings nor their MCPs can turn questions or hooks back on.
    assert options.setting_sources == []
    assert options.strict_mcp_config is True


async def test_claude_works_from_the_users_home(voice, sdk, monkeypatch, tmp_path):
    # «My code folder» is looked for from the home, not from where the backend runs.
    monkeypatch.setenv("HOME", str(tmp_path))
    sdk.script(result(result="hecho"))

    await _ask_for_task(voice)
    await _result_in_the_app(voice)

    assert sdk.options.cwd == tmp_path


async def test_reaching_the_turn_limit_fails_the_delegation_and_says_so(voice, sdk):
    message, error = end_with_error("error_max_turns", errors=["Reached maximum number of turns (7)"])
    sdk.script(message, error=error)

    await _ask_for_task(voice)

    assert await _result_in_the_app(voice) == {
        "ok": False,
        "texto": "Se ha quedado sin turnos: ha llegado al límite de 7 sin terminar.",
    }


async def test_reaching_the_budget_limit_fails_the_delegation_and_says_so(voice, sdk):
    message, error = end_with_error("error_max_budget_usd", errors=["Reached maximum budget ($0.5)"])
    sdk.script(message, error=error)

    await _ask_for_task(voice)

    assert await _result_in_the_app(voice) == {
        "ok": False,
        "texto": "Se ha quedado sin presupuesto: ha llegado al límite de 0,5 dólares sin terminar.",
    }


LIMIT_REACHED = "You've hit your limit · resets 3pm (Europe/Madrid)"

LIMIT_REJECTED = RateLimitEvent(
    rate_limit_info=RateLimitInfo(status="rejected", resets_at=1798000000, rate_limit_type="five_hour"),
    uuid="evento",
    session_id="sesion",
)
"""The CLI reports a `rate_limit_event` when the subscription limit's state changes."""

LIMIT_NOTICE = AssistantMessage(
    content=[TextBlock(text=LIMIT_REACHED)], model="<synthetic>", error="rate_limit"
)
"""The turn the CLI writes instead of the response when the API rejects it for the limit."""


@pytest.mark.parametrize("signal", [LIMIT_REJECTED, LIMIT_NOTICE], ids=["event", "message"])
async def test_running_out_of_the_subscription_limit_fails_the_delegation_and_says_so(voice, sdk, signal):
    message, error = end_with_error("success", errors=[], result_text=LIMIT_REACHED)
    sdk.script(signal, message, error=error)

    await _ask_for_task(voice)

    assert await _result_in_the_app(voice) == {
        "ok": False,
        "texto": "Se ha agotado el límite de tu suscripción de Claude.",
    }


@pytest.mark.parametrize(
    ("subtype", "errors", "result_text", "reason"),
    [
        ("error_during_execution", ["Tool Bash is not available"], None, "Tool Bash is not available"),
        # An API failure arrives as `success` with `is_error` and the explanation in `result`.
        ("success", [], "API Error: 529 Overloaded", "API Error: 529 Overloaded"),
    ],
)
async def test_any_other_claude_failure_is_a_failed_delegation_with_what_the_sdk_says(
    voice, sdk, subtype, errors, result_text, reason
):
    message, error = end_with_error(subtype, errors=errors, result_text=result_text)
    sdk.script(message, error=error)

    await _ask_for_task(voice)

    assert await _result_in_the_app(voice) == {"ok": False, "texto": f"Ha fallado: {reason}"}


async def test_if_the_claude_session_ends_without_a_result_the_delegation_fails(voice, sdk):
    sdk.script()

    await _ask_for_task(voice)

    assert await _result_in_the_app(voice) == {
        "ok": False,
        "texto": "Ha fallado: la sesión de Claude terminó sin resultado",
    }


async def test_cancelling_the_task_stops_claude(voice, sdk):
    sdk.script(hung=True)
    await _ask_for_task(voice)
    await asyncio.wait_for(sdk.working.wait(), 5)
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Vale, se lo pido a Claude."])

    voice.stt.script.append("cancela lo de los logs")
    voice.llm.script += [ToolCall("cancelar_tarea", {"tarea": "los logs"}), "Cancelada."]
    await voice.press()
    await voice.release()

    await voice.wait_until(lambda: sdk.stopped)
    await voice.wait_until(
        lambda: [e["delegacion"]["estado"] for e in _delegation_events(voice)][-1:] == ["cancelada"]
    )
