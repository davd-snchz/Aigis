"""Pipecat's latency breakdown is left in the log at every Turn."""


async def test_each_turn_leaves_its_latency_breakdown_in_the_log(voice, log):
    for phrase in ("hola", "¿qué tal?"):
        voice.stt.script.append(phrase)
        voice.llm.script.append("Bien.")
        await voice.press()
        await voice.release()
        await voice.wait_until(lambda: voice.states[-1:] == ["reposo"] and voice.tts.texts[-1:] == ["Bien."])
        voice.tts.texts.clear()

    breakdowns = [m for m in log if m.startswith("Latencia del Turno")]
    assert len(breakdowns) == 2
    assert all("LLM" in b and "TOTAL" in b for b in breakdowns)
