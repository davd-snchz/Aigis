"""The Interruption: the user can always cut the assistant off."""

from eclipse.adapters.fakes import ToolCall


async def _speaking(voice, response: str, seconds: float):
    """A Turn whose response has been playing for `seconds`."""
    voice.tts.seconds_per_word = 0.2
    voice.stt.script.append("cuéntame algo")
    voice.llm.script.append(response)
    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: "hablando" in voice.states)
    await voice.let_run(seconds)


async def test_pressing_while_it_speaks_leaves_its_turn_with_only_what_was_said_and_the_cut_mark(voice):
    await _speaking(voice, "Primera frase. Segunda frase, que ya no llega a decirse.", 0.6)
    voice.stt.script.append("para")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: len(voice.history) >= 3)

    assert voice.history[:3] == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
        {"role": "user", "content": "para"},
    ]


async def _thinking(voice):
    """A Turn whose response the LLM has started to generate, without anything having played."""
    voice.llm.chunk_delay = 0.3
    voice.stt.script.append("cuéntame algo")
    voice.llm.script.append("Una respuesta que nunca llega a decirse.")
    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: voice.llm_requests)
    await voice.let_run(0.5)  # it has already generated «Una»


async def test_pressing_while_it_thinks_merges_the_new_turn_with_the_previous_one_without_a_trace_of_the_response(
    voice,
):
    await _thinking(voice)
    voice.llm.chunk_delay = 0.01
    voice.stt.script.append("sobre Madrid")
    voice.llm.script.append("Madrid es la capital.")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: len(voice.history) == 2)

    assert voice.history == [
        {"role": "user", "content": "cuéntame algo sobre Madrid"},
        {"role": "assistant", "content": "Madrid es la capital."},
    ]
    assert voice.llm_requests[-1]["messages"][1:] == [
        {"role": "user", "content": "cuéntame algo sobre Madrid"}
    ]
    assert voice.tts.texts == ["Madrid es la capital."]


async def test_press_and_release_without_voice_while_it_speaks_only_silences_it(voice):
    await _speaking(voice, "Primera frase. Segunda frase, que ya no llega a decirse.", 0.6)
    voice.stt.script.append("")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: voice.states[-1] == "reposo")
    await voice.let_run(0.5)

    assert voice.history == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
    ]
    assert len(voice.llm_requests) == 1


async def test_hush_while_it_speaks_silences_it_with_the_cut_mark(voice):
    await _speaking(voice, "Primera frase. Segunda frase, que ya no llega a decirse.", 0.6)

    await voice.client_message("callar")
    await voice.wait_until(lambda: voice.states[-1] == "reposo")
    await voice.let_run(0.5)

    assert voice.history == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
    ]
    assert len(voice.llm_requests) == 1


async def test_hush_while_it_thinks_discards_the_response_without_a_trace(voice):
    await _thinking(voice)

    await voice.client_message("callar")
    await voice.wait_until(lambda: voice.states[-1] == "reposo")
    await voice.let_run(1.0)

    assert voice.history == [{"role": "user", "content": "cuéntame algo"}]
    assert voice.tts.texts == []
    assert len(voice.llm_requests) == 1


async def test_hush_while_idle_does_nothing(voice):
    await voice.client_message("callar")
    await voice.let_run(0.3)

    assert voice.history == []
    assert voice.llm_requests == []
    assert voice.states == []


async def _with_tool(voice) -> list[dict]:
    """Registers a tool in the LLM; returns the list of its calls."""
    calls = []

    async def check_time(params):
        calls.append(params.arguments)
        await params.result_callback({"hora": "12:00"})

    voice.llm.register_function("consultar_hora", check_time)
    return calls


async def test_without_interrupting_the_tool_call_runs(voice):
    calls = await _with_tool(voice)
    voice.stt.script.append("qué hora es")
    voice.llm.script += [ToolCall("consultar_hora", {"zona": "Madrid"}), "Son las doce."]

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: voice.tts.texts == ["Son las doce."])

    assert calls == [{"zona": "Madrid"}]


async def test_interrupting_discards_the_tool_call_that_has_not_run_yet(voice):
    calls = await _with_tool(voice)
    voice.llm.chunk_delay = 0.3
    voice.stt.script.append("qué hora es")
    voice.llm.script.append(ToolCall("consultar_hora", {"zona": "Madrid"}))
    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: voice.llm_requests)
    await voice.let_run(0.4)  # the tool's name has arrived; its arguments haven't yet

    await voice.client_message("callar")
    await voice.let_run(1.0)

    assert calls == []
    assert voice.history == [{"role": "user", "content": "qué hora es"}]
    assert len(voice.llm_requests) == 1


def _notices(voice, type: str) -> list[dict]:
    return [d for d in voice.client_messages("server-message") if d.get("tipo") == type]


async def test_the_client_receives_the_cut_turn_with_only_what_was_said(voice):
    await _speaking(voice, "Primera frase. Segunda frase, que ya no llega a decirse.", 0.6)

    await voice.client_message("callar")
    await voice.wait_until(lambda: _notices(voice, "corte"))

    assert _notices(voice, "corte") == [{"tipo": "corte", "texto": "Primera frase.—"}]


async def test_the_response_cut_while_it_thinks_does_not_reach_the_client(voice):
    await _thinking(voice)

    await voice.client_message("callar")
    await voice.wait_until(lambda: voice.states[-1] == "reposo")
    await voice.let_run(0.5)

    assert voice.tts.texts == []
    assert voice.client_messages("bot-output") == []


async def test_the_client_knows_nothing_got_said_if_the_first_sentence_is_cut(voice):
    await _speaking(voice, "Una primera frase bastante larga que no llega a terminar.", 0.3)

    await voice.client_message("callar")
    await voice.wait_until(lambda: _notices(voice, "corte"))

    assert _notices(voice, "corte") == [{"tipo": "corte", "texto": ""}]
    assert voice.history == [{"role": "user", "content": "cuéntame algo"}]


async def test_the_client_knows_the_user_turn_was_merged_with_the_previous_one(voice):
    await _thinking(voice)
    voice.stt.script.append("sobre Madrid")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: _notices(voice, "union"))

    assert _notices(voice, "union") == [{"tipo": "union", "texto": "cuéntame algo sobre Madrid"}]


async def test_a_turn_after_a_response_is_not_merged(voice):
    voice.stt.script += ["hola", "adiós"]
    voice.llm.script += ["Hola.", "Adiós."]
    for turns in (2, 4):
        await voice.press()
        await voice.release()
        await voice.wait_until(lambda: len(voice.history) == turns and voice.states[-1] == "reposo")

    assert _notices(voice, "union") == []
