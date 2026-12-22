"""El razonamiento del LLM nunca se dice en voz alta ni llega al historial."""

from eclipse.adaptadores.falsos import ConRazonamiento


async def test_el_reasoning_content_no_llega_al_tts_ni_al_historial(voz):
    voz.stt.guion.append("¿qué hora es?")
    voz.llm.guion.append(
        ConRazonamiento(razonamiento="El usuario pregunta la hora. Miro el reloj.", texto="Son las tres.")
    )

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.tts.textos == ["Son las tres."]
    assert voz.historial[-1] == {"role": "assistant", "content": "Son las tres."}


async def test_un_think_inicial_no_llega_al_tts_ni_al_historial(voz):
    voz.stt.guion.append("¿qué hora es?")
    voz.llm.guion.append("<think>El usuario pregunta la hora. Miro el reloj.</think>Son las tres.")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.tts.textos == ["Son las tres."]
    assert voz.historial[-1] == {"role": "assistant", "content": "Son las tres."}
