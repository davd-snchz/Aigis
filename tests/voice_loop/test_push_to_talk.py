"""A Turn in push-to-talk Mode: press opens the user's Turn and release closes it."""


async def test_press_speak_and_release_takes_the_llm_response_to_the_tts(voice):
    voice.stt.script.append("hola qué tal")
    voice.llm.script.append("Hola. Todo bien por aquí.")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: voice.tts.texts == ["Hola.", "Todo bien por aquí."])

    assert voice.llm_requests[-1]["messages"][-1] == {"role": "user", "content": "hola qué tal"}


async def test_the_history_keeps_the_user_turn_and_the_assistant_turn(voice):
    voice.stt.script.append("hola qué tal")
    voice.llm.script.append("Hola. Todo bien por aquí.")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: len(voice.history) == 2)

    assert voice.history == [
        {"role": "user", "content": "hola qué tal"},
        {"role": "assistant", "content": "Hola. Todo bien por aquí."},
    ]


async def test_press_and_release_without_voice_makes_no_turn_and_no_response(voice):
    voice.stt.script.append("")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: voice.client_messages("user-stopped-speaking"))
    await voice.let_run(0.3)

    assert voice.history == []
    assert voice.llm_requests == []
    assert voice.tts.texts == []
