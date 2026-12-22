"""Hands-free Mode: the voice detector and the turn analyzer decide, without pressing anything."""


async def _hands_free(voice):
    await voice.client_message("modo", {"modo": "manos_libres"})


async def test_in_hands_free_speaking_and_finishing_the_sentence_is_a_turn(voice):
    await _hands_free(voice)
    voice.llm.script.append("Hola. Todo bien por aquí.")

    await voice.say("hola qué tal")
    await voice.wait_until(lambda: len(voice.history) == 2)

    assert voice.history == [
        {"role": "user", "content": "hola qué tal"},
        {"role": "assistant", "content": "Hola. Todo bien por aquí."},
    ]


async def test_a_pause_mid_sentence_does_not_close_the_turn(voice):
    await _hands_free(voice)
    voice.turn_analyzer.verdicts += [False, True]
    voice.llm.script.append("Mañana hace sol.")

    await voice.say("qué tiempo hará")
    await voice.let_run(1.0)
    assert voice.llm_requests == []

    await voice.say("mañana en Madrid")
    await voice.wait_until(lambda: len(voice.history) == 2)

    assert voice.history == [
        {"role": "user", "content": "qué tiempo hará mañana en Madrid"},
        {"role": "assistant", "content": "Mañana hace sol."},
    ]


async def test_the_user_text_arrives_at_the_end_of_each_segment(voice):
    await _hands_free(voice)
    voice.turn_analyzer.verdicts += [False, True]

    await voice.say("qué tiempo hará")
    await voice.wait_until(lambda: voice.client_messages("user-transcription"))

    assert voice.llm_requests == []
    assert [t["text"] for t in voice.client_messages("user-transcription")] == ["qué tiempo hará"]


async def test_speaking_over_the_assistant_interrupts_it_with_the_cut_mark(voice):
    await _hands_free(voice)
    voice.tts.seconds_per_word = 0.2
    voice.llm.script.append("Primera frase. Segunda frase, que ya no llega a decirse.")
    await voice.say("cuéntame algo")
    await voice.wait_until(lambda: "hablando" in voice.states)
    await voice.let_run(0.6)

    await voice.say("para")
    await voice.wait_until(lambda: len(voice.history) >= 3)

    assert voice.history[:3] == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
        {"role": "user", "content": "para"},
    ]


async def _speak_into_the_air(voice):
    """Speaks into the mic without anybody transcribing it."""
    await voice.start_speaking()
    await voice.let_run(0.4)
    await voice.stop_speaking()
    await voice.let_run(0.5)


async def test_in_push_to_talk_speaking_without_pressing_is_not_a_turn(voice):
    await _speak_into_the_air(voice)

    assert voice.states == []
    assert voice.history == []


async def test_going_back_to_push_to_talk_without_reconnecting_stops_the_detector(voice):
    await _hands_free(voice)
    await voice.client_message("modo", {"modo": "push_to_talk"})

    await _speak_into_the_air(voice)
    assert voice.history == []

    voice.stt.script.append("ahora sí")
    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: len(voice.history) == 2)
    assert voice.history[0] == {"role": "user", "content": "ahora sí"}


async def test_in_hands_free_press_does_not_open_a_turn(voice):
    await _hands_free(voice)

    await voice.press()
    await voice.release()
    await voice.let_run(0.5)

    assert voice.states == []


async def test_a_segment_without_words_closes_the_turn_right_away_and_without_a_response(voice):
    await _hands_free(voice)

    await voice.say("")  # a cough
    await voice.wait_until(lambda: voice.states == ["escuchando", "reposo"], timeout=1.5)

    assert voice.history == []
    assert voice.llm_requests == []
