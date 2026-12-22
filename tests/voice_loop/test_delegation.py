"""The Delegation: the user asks for a task out loud and hears about the result while Idle."""

import asyncio
import json
from datetime import datetime, timezone

from eclipse.adapters.fakes import ToolCall
from eclipse.config import DEFAULT_CONTEXT_TOKENS
from eclipse.context import estimated_tokens
from eclipse.delegation import DelegationManager, Result, create_delegated_agent
from eclipse.thresholds import CONTEXT_RESERVED_FOR_RESPONSE
from tests.voice_loop.seam import Seam

BRIEF = "Revisa los logs del servidor de esta mañana y dime si hay errores."
ACKNOWLEDGEMENT = "Vale, le pido a Claude que revise los logs del servidor; te aviso."


def _delegate(description: str = "revisar los logs", brief: str = BRIEF) -> ToolCall:
    return ToolCall("delegar_tarea", {"descripcion": description, "encargo": brief})


async def _ask_for_task(voice, *, acknowledgement: str = ACKNOWLEDGEMENT, **call):
    """A user Turn asking for a task; the LLM delegates it and acknowledges it."""
    voice.stt.script.append("pídele a Claude que revise los logs")
    voice.llm.script += [_delegate(**call), acknowledgement]
    await voice.press()
    await voice.release()


async def test_asking_for_a_task_delegates_it_and_the_assistant_acknowledges_the_brief(voice):
    await _ask_for_task(voice)
    await voice.wait_until(lambda: voice.tts.texts == [ACKNOWLEDGEMENT])

    assert voice.agent.briefs == [BRIEF]
    assert "delegar_tarea" in [t["function"]["name"] for t in voice.llm_requests[0]["tools"]]
    assert len(voice.llm_requests) == 2


RESULT = "En los logs hay tres errores de conexión con la base de datos, todos de las nueve."
NOTICE = "Claude ha revisado los logs: hay tres errores de conexión con la base de datos."


def _notice_requests(voice) -> list[dict]:
    """The requests to the LLM that carry a Delegation notice to announce."""
    return [
        r for r in voice.llm_requests if "Delegación" in str(r["messages"][-1].get("content"))
    ]


async def test_the_result_is_announced_while_idle_as_an_assistant_turn(voice):
    voice.agent.script.append(Result(ok=True, text=RESULT))
    await _ask_for_task(voice)
    voice.llm.script.append(NOTICE)

    await voice.wait_until(lambda: voice.history[-1:] == [{"role": "assistant", "content": NOTICE}])

    [request] = _notice_requests(voice)
    notice = request["messages"][-1]["content"]
    assert "revisar los logs" in notice and RESULT in notice
    assert voice.tts.texts == [ACKNOWLEDGEMENT, NOTICE]


async def test_the_notice_does_not_play_while_the_assistant_speaks(voice):
    voice.tts.seconds_per_word = 0.2  # the acknowledgement plays ~2 s; the Delegation ends sooner
    voice.agent.script.append(Result(ok=True, text=RESULT))
    await _ask_for_task(voice)
    voice.llm.script.append(NOTICE)

    await voice.wait_until(lambda: voice.tts.texts[-1:] == [NOTICE], timeout=8)
    await voice.wait_until(lambda: voice.states[-1] == "reposo")

    # The notice is a Turn of its own, which starts once the acknowledgement has finished playing.
    assert voice.states[-5:] == ["hablando", "reposo", "pensando", "hablando", "reposo"]
    assert voice.tts.texts == [ACKNOWLEDGEMENT, NOTICE]


async def test_the_notice_does_not_play_while_the_user_holds_the_control(voice):
    voice.agent.seconds = 0.5
    await _ask_for_task(voice)
    await voice.wait_until(lambda: voice.states[-2:] == ["hablando", "reposo"])
    voice.stt.script.append("")
    voice.llm.script.append(NOTICE)

    await voice.press()
    await voice.let_run(2.5)
    assert _notice_requests(voice) == []

    await voice.release()
    await voice.wait_until(lambda: voice.tts.texts[-1:] == [NOTICE], timeout=5)


async def test_with_several_pending_notices_one_comes_out_per_idle_in_order_of_arrival(voice):
    voice.agent.script += [
        Result(ok=True, text="Logs revisados."),
        Result(ok=True, text="Tests en verde."),
    ]
    voice.llm.script += [
        _delegate("revisar los logs"),
        "Vale, le pido a Claude que revise los logs.",
        _delegate("pasar los tests", "Pasa los tests del repositorio."),
        "Vale, le pido a Claude que pase los tests.",
        "Los logs están revisados.",
        "Los tests están en verde.",
    ]
    voice.stt.script += ["revisa los logs", "y pasa los tests", ""]
    for acknowledgements in (1, 2):
        await voice.press()
        await voice.release()
        await voice.wait_until(
            lambda: voice.states.count("hablando") == acknowledgements and voice.states[-1] == "reposo"
        )
    # With the control held there is no Idle: both notices pile up in the inbox.
    await voice.press()
    await voice.wait_until(lambda: len(voice.agent.briefs) == 2)
    await voice.let_run(0.3)
    await voice.release()

    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Los tests están en verde."], timeout=8)

    first, second = _notice_requests(voice)
    assert "revisar los logs" in first["messages"][-1]["content"]
    assert "pasar los tests" in second["messages"][-1]["content"]
    # The second notice is another Turn: it arrives once the first has been said.
    assert second["messages"][-2] == {"role": "assistant", "content": "Los logs están revisados."}
    assert voice.tts.texts[-2:] == ["Los logs están revisados.", "Los tests están en verde."]


async def _notice_of_a_failing_delegation(voice, failure) -> str:
    voice.agent.script.append(failure)
    await _ask_for_task(voice)
    voice.llm.script.append("Claude no ha podido revisar los logs.")
    await voice.wait_until(lambda: _notice_requests(voice))
    [request] = _notice_requests(voice)
    return request["messages"][-1]["content"]


async def test_a_failed_delegation_is_announced_with_its_reason(voice):
    reason = "no tengo permiso para leer /var/log"

    notice = await _notice_of_a_failing_delegation(voice, Result(ok=False, text=reason))

    assert "fallado" in notice and reason in notice
    assert "terminado" not in notice


async def test_if_the_delegated_agent_breaks_the_delegation_is_announced_as_failed(voice):
    notice = await _notice_of_a_failing_delegation(voice, ConnectionError("sin conexión con la API"))

    assert "fallado" in notice and "sin conexión con la API" in notice


async def test_an_interrupted_notice_counts_as_delivered_and_is_not_repeated(voice):
    voice.agent.script.append(Result(ok=True, text=RESULT))
    voice.tts.seconds_per_word = 0.2
    await _ask_for_task(voice)
    voice.llm.script.append("Claude ha revisado los logs. Hay tres errores de conexión de las nueve.")
    await voice.wait_until(lambda: _notice_requests(voice), timeout=6)
    await voice.wait_until(lambda: voice.states[-1] == "hablando")
    await voice.let_run(1.4)  # it has already said the first sentence, of five words

    await voice.client_message("callar")
    await voice.let_run(2.5)

    assert len(_notice_requests(voice)) == 1
    assert voice.history[-1] == {"role": "assistant", "content": "Claude ha revisado los logs.—"}


async def test_an_interruption_does_not_cancel_a_job_already_started(voice):
    voice.agent.seconds = 1.5
    voice.agent.script.append(Result(ok=True, text=RESULT))
    voice.tts.seconds_per_word = 0.2
    await _ask_for_task(voice)
    await voice.wait_until(lambda: voice.states[-1:] == ["hablando"])
    await voice.let_run(0.5)

    await voice.client_message("callar")
    voice.tts.seconds_per_word = 0.05
    voice.llm.script.append(NOTICE)

    await voice.wait_until(lambda: voice.tts.texts[-1:] == [NOTICE], timeout=6)
    [request] = _notice_requests(voice)
    assert RESULT in request["messages"][-1]["content"]


async def test_without_an_active_device_the_notice_waits_and_plays_at_the_first_idle_after_reconnecting(
    test_config,
):
    config = test_config.load()
    async with Seam(config) as first:
        first.agent.seconds = 0.5
        first.agent.script.append(Result(ok=True, text=RESULT))
        await _ask_for_task(first)
        await first.wait_until(lambda: first.tts.texts == [ACKNOWLEDGEMENT])
    agent, delegations = first.agent, first.delegations

    await asyncio.sleep(1.5)  # the Delegation finishes with nobody connected
    assert agent.briefs == [BRIEF]
    assert _notice_requests(first) == []

    async with Seam(config, agent=agent, delegations=delegations) as second:
        second.llm.script.append(NOTICE)
        await second.wait_until(lambda: second.tts.texts == [NOTICE])

    [request] = _notice_requests(second)
    assert RESULT in request["messages"][-1]["content"]


def _delegation_events(voice) -> list[dict]:
    return [d for d in voice.client_messages("server-message") if d.get("tipo") == "delegacion"]


async def test_the_app_receives_the_creation_the_state_change_with_the_result_and_the_announcement(voice):
    voice.agent.seconds = 0.3
    voice.agent.script.append(Result(ok=True, text=RESULT))
    await _ask_for_task(voice)
    voice.llm.script.append(NOTICE)

    await voice.wait_until(lambda: len(_delegation_events(voice)) == 3, timeout=6)

    created, changed, announced = _delegation_events(voice)
    assert [e["evento"] for e in (created, changed, announced)] == ["alta", "estado", "anunciada"]
    assert created["delegacion"] | {"inicio": None, "segundos_en_curso": None} == {
        "id": "1",
        "descripcion": "revisar los logs",
        "encargo": BRIEF,
        "agente": "Agente falso",
        "estado": "en_curso",
        "inicio": None,
        "fin": None,
        "segundos_en_curso": None,
        "resultado": None,
        "anunciada": False,
        "arranque": created["delegacion"]["arranque"],
    }
    assert datetime.fromisoformat(created["delegacion"]["inicio"]).tzinfo is not None
    assert 0 <= created["delegacion"]["segundos_en_curso"] < 1
    assert changed["delegacion"]["estado"] == "terminada"
    assert changed["delegacion"]["resultado"] == {"ok": True, "texto": RESULT}
    assert datetime.fromisoformat(changed["delegacion"]["fin"]) >= datetime.fromisoformat(
        created["delegacion"]["inicio"]
    )
    assert changed["delegacion"]["anunciada"] is False
    assert announced["delegacion"] == changed["delegacion"] | {"anunciada": True}


async def test_the_app_can_ask_for_the_delegations_of_the_current_backend_boot(voice):
    voice.agent.seconds = 5
    await _ask_for_task(voice)
    await voice.wait_until(lambda: _delegation_events(voice))
    [created] = _delegation_events(voice)

    view = voice.delegations.for_the_app()

    [delegation] = view["delegaciones"]
    # The same as when created, except the time in progress, which keeps counting.
    assert delegation | {"segundos_en_curso": None} == created["delegacion"] | {"segundos_en_curso": None}
    assert delegation["segundos_en_curso"] >= created["delegacion"]["segundos_en_curso"]
    # After restarting the backend the boot is another: the app knows the ones it had were lost.
    assert created["delegacion"]["arranque"] == view["arranque"]
    other_boot = DelegationManager(voice.agent).for_the_app()
    assert other_boot == {"arranque": other_boot["arranque"], "delegaciones": []}
    assert other_boot["arranque"] != view["arranque"]


async def test_in_hands_free_the_notice_waits_for_the_user_to_stop_speaking(voice):
    await voice.client_message("modo", {"modo": "manos_libres"})
    voice.agent.seconds = 0.5
    voice.stt.script.append("pídele a Claude que revise los logs")
    voice.llm.script += [_delegate(), ACKNOWLEDGEMENT]
    await voice.start_speaking()
    await voice.let_run(0.4)
    await voice.stop_speaking()
    await voice.wait_until(lambda: voice.states[-2:] == ["hablando", "reposo"])
    voice.turn_analyzer.verdicts.append(False)  # a pause mid-sentence: their Turn goes on
    voice.llm.script.append(NOTICE)

    await voice.start_speaking()
    await voice.let_run(2.0)
    assert _notice_requests(voice) == []
    await voice.stop_speaking()
    await voice.let_run(1.5)
    assert _notice_requests(voice) == []


def _tool_result(voice, name: str) -> dict:
    """What the last call to the tool `name` returned to the LLM, as it read it."""
    for request in reversed(voice.llm_requests):
        messages = request["messages"]
        calls = {
            call["id"]: call["function"]["name"]
            for m in messages
            for call in m.get("tool_calls") or []
        }
        for m in reversed(messages):
            if m.get("role") == "tool" and calls.get(m["tool_call_id"]) == name:
                return json.loads(m["content"])
    raise AssertionError(f"the LLM has not received the result of {name}")


async def _ask(voice, phrase: str, *responses):
    """A user Turn that the LLM answers with `responses` (tools and text)."""
    voice.stt.script.append(phrase)
    voice.llm.script += list(responses)
    await voice.press()
    await voice.release()


class _Clock:
    """The Delegations' time, which the test moves forward by hand."""

    def __init__(self, time: datetime):
        self.time = time

    def __call__(self) -> datetime:
        return self.time


async def test_task_status_gives_each_delegation_with_its_state_and_its_start_time_or_its_result(
    test_config,
):
    clock = _Clock(datetime(2026, 12, 21, 9, 41, tzinfo=timezone.utc))
    config = test_config.load()
    agent = create_delegated_agent(config.delegated_agent)
    delegations = DelegationManager(agent, now=clock)
    async with Seam(config, agent=agent, delegations=delegations) as voice:
        voice.agent.script += [Result(ok=True, text=RESULT)]
        await _ask_for_task(voice)
        await voice.wait_until(lambda: voice.tts.texts == [ACKNOWLEDGEMENT])
        voice.agent.seconds = 60
        clock.time = clock.time.replace(minute=50)
        await _ask_for_task(voice, description="pasar los tests", acknowledgement="Vale, pasa los tests.")
        await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Vale, pasa los tests."])
        clock.time = clock.time.replace(minute=53)

        await _ask(
            voice,
            "¿cómo van mis encargos?",
            ToolCall("estado_tareas", {}),
            "Los logs están revisados y los tests siguen en curso.",
        )
        await voice.wait_until(
            lambda: voice.tts.texts[-1:] == ["Los logs están revisados y los tests siguen en curso."]
        )
    await delegations.close()

    logs, tests = _tool_result(voice, "estado_tareas")["tareas"]
    assert logs == {
        "id": "1",
        "descripcion": "revisar los logs",
        "estado": "terminada",
        "resultado": RESULT,
    }
    assert tests == {
        "id": "2",
        "descripcion": "pasar los tests",
        "estado": "en_curso",
        "inicio": clock.time.replace(minute=50).astimezone().strftime("%H:%M"),
        "minutos_en_curso": 3,
    }


async def _two_delegations_in_progress(voice):
    voice.agent.seconds = 60
    await _ask_for_task(voice, description="revisar los logs", acknowledgement="Vale, reviso los logs.")
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Vale, reviso los logs."])
    await _ask_for_task(
        voice,
        description="pasar los tests",
        brief="Pasa los tests del repositorio.",
        acknowledgement="Vale, paso los tests.",
    )
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Vale, paso los tests."])


def _delegation_states(voice) -> dict[str, str]:
    """The last state the app knows of each Delegation, by description."""
    return {
        e["delegacion"]["descripcion"]: e["delegacion"]["estado"]
        for e in _delegation_events(voice)
    }


async def test_cancel_task_by_description_cancels_the_right_delegation_among_several(voice):
    await _two_delegations_in_progress(voice)

    await _ask(
        voice,
        "olvida lo de los logs",
        ToolCall("cancelar_tarea", {"tarea": "lo de los logs"}),
        "Vale, olvido lo de los logs.",
    )
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Vale, olvido lo de los logs."])

    assert _delegation_states(voice) == {
        "revisar los logs": "cancelada",
        "pasar los tests": "en_curso",
    }
    assert _tool_result(voice, "cancelar_tarea") == {
        "id": "1",
        "descripcion": "revisar los logs",
        "estado": "cancelada",
    }
    await voice.delegations.close()


async def test_cancel_task_by_id(voice):
    await _two_delegations_in_progress(voice)

    await _ask(
        voice,
        "cancela la tarea dos",
        ToolCall("cancelar_tarea", {"tarea": "2"}),
        "Hecho, cancelada.",
    )
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Hecho, cancelada."])

    assert _delegation_states(voice) == {
        "revisar los logs": "en_curso",
        "pasar los tests": "cancelada",
    }
    await voice.delegations.close()


async def test_if_the_description_matches_several_it_cancels_none(voice):
    await _two_delegations_in_progress(voice)

    await _ask(
        voice,
        "olvida lo de Claude",
        ToolCall("cancelar_tarea", {"tarea": "lo de Claude"}),
        "¿Cuál de las dos?",
    )
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["¿Cuál de las dos?"])

    assert set(_delegation_states(voice).values()) == {"en_curso"}
    result = _tool_result(voice, "cancelar_tarea")
    assert "error" in result
    assert [t["descripcion"] for t in result["en_curso"]] == [
        "revisar los logs",
        "pasar los tests",
    ]
    await voice.delegations.close()


async def test_two_simultaneous_delegations_finish_and_are_announced_separately(voice):
    voice.agent.seconds = 1.5
    voice.agent.script += [
        Result(ok=True, text="Hay tres errores en los logs."),
        Result(ok=True, text="Todos los tests pasan."),
    ]
    await _ask_for_task(voice, description="revisar los logs", acknowledgement="Vale, reviso los logs.")
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Vale, reviso los logs."])
    await _ask_for_task(
        voice,
        description="pasar los tests",
        brief="Pasa los tests del repositorio.",
        acknowledgement="Vale, paso los tests.",
    )
    # Both work at the same time.
    await voice.wait_until(
        lambda: _delegation_states(voice)
        == {"revisar los logs": "en_curso", "pasar los tests": "en_curso"}
    )
    voice.llm.script += ["Los logs tienen tres errores.", "Los tests pasan."]

    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Los tests pasan."], timeout=8)

    logs, tests = _notice_requests(voice)
    assert "revisar los logs" in logs["messages"][-1]["content"]
    assert "Hay tres errores en los logs." in logs["messages"][-1]["content"]
    assert "pasar los tests" in tests["messages"][-1]["content"]
    assert "Todos los tests pasan." in tests["messages"][-1]["content"]
    assert tests["messages"][-2] == {"role": "assistant", "content": "Los logs tienen tres errores."}
    assert [e["evento"] for e in _delegation_events(voice)].count("anunciada") == 2


async def test_a_very_long_result_keeps_both_the_notice_and_task_status_within_the_context(voice):
    very_long = "En el log hay una línea de error más. " * 3000  # ~114,000 characters
    voice.agent.script.append(Result(ok=True, text=very_long))
    await _ask_for_task(voice)
    voice.llm.script.append(NOTICE)
    await voice.wait_until(lambda: voice.tts.texts[-1:] == [NOTICE], timeout=6)
    await _ask(
        voice,
        "¿cómo va lo de los logs?",
        ToolCall("estado_tareas", {}),
        "Ya está: hay muchos errores.",
    )
    await voice.wait_until(lambda: voice.tts.texts[-1:] == ["Ya está: hay muchos errores."])

    context = DEFAULT_CONTEXT_TOKENS
    for request in voice.llm_requests:
        used = estimated_tokens(request["messages"]) + estimated_tokens(request["tools"])
        assert used + CONTEXT_RESERVED_FOR_RESPONSE <= context
    # The LLM reads the beginning of the Result; the full text reaches the app.
    [request] = _notice_requests(voice)
    assert very_long[:200] in request["messages"][-1]["content"]
    [changed] = [e for e in _delegation_events(voice) if e["evento"] == "estado"]
    assert changed["delegacion"]["resultado"]["texto"] == very_long


async def test_the_app_receives_how_long_it_has_been_in_progress_by_the_backend_clock(test_config):
    # The app doesn't subtract its clock from the backend's: it counts from what the backend says.
    clock = _Clock(datetime(2026, 12, 21, 9, 41, tzinfo=timezone.utc))
    config = test_config.load()
    agent = create_delegated_agent(config.delegated_agent)
    delegations = DelegationManager(agent, now=clock)
    async with Seam(config, agent=agent, delegations=delegations) as voice:
        voice.agent.seconds = 60
        await _ask_for_task(voice)
        await voice.wait_until(lambda: _delegation_events(voice))
        clock.time = clock.time.replace(minute=44, second=30)

        [in_progress] = delegations.for_the_app()["delegaciones"]
    await delegations.close()
    [cancelled] = delegations.for_the_app()["delegaciones"]

    [created] = _delegation_events(voice)
    assert created["delegacion"]["segundos_en_curso"] == 0
    assert in_progress["segundos_en_curso"] == 210
    assert cancelled["segundos_en_curso"] is None
