"""What the app receives over RTVI during a Turn."""


async def test_the_client_receives_the_transcript_of_the_user_turn(voice):
    voice.stt.script.append("hola qué tal")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: voice.client_messages("user-transcription"))

    [transcript] = voice.client_messages("user-transcription")
    assert transcript["text"] == "hola qué tal"
    assert transcript["final"] is True


async def test_the_client_receives_the_states_listening_thinking_speaking_and_idle(voice):
    voice.stt.script.append("hola qué tal")
    voice.llm.script.append("Hola.")

    await voice.press()
    await voice.wait_until(lambda: voice.states == ["escuchando"])
    await voice.release()
    await voice.wait_until(lambda: len(voice.history) == 2 and voice.states[-1] == "reposo")

    assert voice.states == ["escuchando", "pensando", "hablando", "reposo"]


async def test_press_and_release_without_voice_goes_back_to_idle_without_thinking(voice):
    voice.stt.script.append("")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: voice.states[-1:] == ["reposo"])

    assert voice.states == ["escuchando", "reposo"]
