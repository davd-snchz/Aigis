"""The LLM's reasoning is never said out loud nor reaches the history."""

from eclipse.adapters.fakes import WithReasoning


async def test_reasoning_content_reaches_neither_the_tts_nor_the_history(voice):
    voice.stt.script.append("¿qué hora es?")
    voice.llm.script.append(
        WithReasoning(reasoning="El usuario pregunta la hora. Miro el reloj.", text="Son las tres.")
    )

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: len(voice.history) == 2)

    assert voice.tts.texts == ["Son las tres."]
    assert voice.history[-1] == {"role": "assistant", "content": "Son las tres."}


async def test_a_leading_think_reaches_neither_the_tts_nor_the_history(voice):
    voice.stt.script.append("¿qué hora es?")
    voice.llm.script.append("<think>El usuario pregunta la hora. Miro el reloj.</think>Son las tres.")

    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: len(voice.history) == 2)

    assert voice.tts.texts == ["Son las tres."]
    assert voice.history[-1] == {"role": "assistant", "content": "Son las tres."}
