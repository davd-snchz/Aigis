"""El desglose de latencia de Pipecat queda en el log en cada Turno."""


async def test_cada_turno_deja_en_el_log_su_desglose_de_latencia(voz, registro):
    for frase in ("hola", "¿qué tal?"):
        voz.stt.script.append(frase)
        voz.llm.script.append("Bien.")
        await voz.pulsar()
        await voz.soltar()
        await voz.esperar(lambda: voz.estados[-1:] == ["reposo"] and voz.tts.texts[-1:] == ["Bien."])
        voz.tts.texts.clear()

    desgloses = [m for m in registro if m.startswith("Latencia del Turno")]
    assert len(desgloses) == 2
    assert all("LLM" in d and "TOTAL" in d for d in desgloses)
