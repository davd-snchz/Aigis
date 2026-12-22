"""The False interruption: in hands-free, a cough or an echo doesn't cost the user the response."""

RESPONSE = (
    "Primera frase, que dura un rato. Segunda frase, que también dura. "
    "Tercera frase, algo más larga que las otras. Cuarta frase, y se acaba."
)
"""About five seconds of voice with the fake TTS at 0.2 s per word."""


def _notices(voice, type: str) -> list[dict]:
    return [
        data
        for data in voice.client_messages("server-message")
        if data.get("tipo") == type
    ]


async def _speaking_in_hands_free(voice, response: str = RESPONSE):
    """The assistant has been speaking for a moment, in hands-free."""
    await voice.client_message("modo", {"modo": "manos_libres"})
    voice.tts.seconds_per_word = 0.2
    voice.llm.script.append(response)
    await voice.say("cuéntame algo")
    await voice.wait_until(lambda: "hablando" in voice.states)
    await voice.let_run(0.2)


async def test_voice_while_it_speaks_warns_of_a_possible_interruption_and_the_assistant_goes_on(voice):
    await _speaking_in_hands_free(voice)

    await voice.start_speaking()
    await voice.wait_until(lambda: _notices(voice, "posible_interrupcion"))
    await voice.let_run(0.8)

    assert _notices(voice, "posible_interrupcion") == [
        {"tipo": "posible_interrupcion", "ganancia": 0.2}
    ]
    assert voice.states[-1] == "hablando"
    assert _notices(voice, "corte") == []


async def test_an_stt_word_confirms_the_interruption_and_the_turn_ends_with_the_cut_mark(voice):
    await _speaking_in_hands_free(voice, "Primera frase. Segunda frase, que ya no llega a decirse.")
    voice.llm.script.append("Vale, me callo.")

    await voice.say("para")
    await voice.wait_until(lambda: len(voice.history) == 4, timeout=3)

    assert voice.history == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
        {"role": "user", "content": "para"},
        {"role": "assistant", "content": "Vale, me callo."},
    ]


async def test_speaking_on_past_the_continuous_voice_limit_confirms_the_interruption_without_words(voice):
    await _speaking_in_hands_free(voice)

    await voice.start_speaking()
    await voice.wait_until(lambda: _notices(voice, "posible_interrupcion"))
    await voice.let_run(1.2)
    assert _notices(voice, "corte") == []

    await voice.wait_until(lambda: _notices(voice, "corte"), timeout=0.6)
    assert voice.states[-1] == "escuchando"
    assert voice.history[1]["content"].endswith("—")


async def test_a_segment_without_words_restores_the_volume_and_the_assistant_finishes_its_response(voice):
    await _speaking_in_hands_free(voice)

    await voice.say("")  # a cough
    await voice.wait_until(lambda: _notices(voice, "recuperar_volumen"))
    assert voice.states[-1] == "hablando"

    await voice.wait_until(lambda: voice.states[-1] == "reposo", timeout=8)
    assert voice.history == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": RESPONSE},
    ]
    assert _notices(voice, "corte") == []
    assert len(voice.llm_requests) == 1


async def test_if_the_assistant_finishes_while_deciding_its_turn_stays_whole_and_what_was_said_is_a_turn(
    voice,
):
    await _speaking_in_hands_free(voice, "Vale, ya está hecho.")
    voice.llm.script.append("Claro, dime.")

    await voice.say("y otra cosa", seconds=0.8)
    await voice.wait_until(lambda: len(voice.history) == 4)

    assert voice.history == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Vale, ya está hecho."},
        {"role": "user", "content": "y otra cosa"},
        {"role": "assistant", "content": "Claro, dime."},
    ]
    assert _notices(voice, "corte") == []
    assert _notices(voice, "recuperar_volumen") == [{"tipo": "recuperar_volumen"}]
