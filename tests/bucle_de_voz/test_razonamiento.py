"""El razonamiento del LLM nunca se dice en voz alta ni llega al historial."""

from eclipse.adapters.fakes import WithReasoning


async def test_el_reasoning_content_no_llega_al_tts_ni_al_historial(voz):
    voz.stt.script.append("¿qué hora es?")
    voz.llm.script.append(
        WithReasoning(reasoning="El usuario pregunta la hora. Miro el reloj.", text="Son las tres.")
    )

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.tts.texts == ["Son las tres."]
    assert voz.historial[-1] == {"role": "assistant", "content": "Son las tres."}


async def test_un_think_inicial_no_llega_al_tts_ni_al_historial(voz):
    voz.stt.script.append("¿qué hora es?")
    voz.llm.script.append("<think>El usuario pregunta la hora. Miro el reloj.</think>Son las tres.")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.tts.texts == ["Son las tres."]
    assert voz.historial[-1] == {"role": "assistant", "content": "Son las tres."}
