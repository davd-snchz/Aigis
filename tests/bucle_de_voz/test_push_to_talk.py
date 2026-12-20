"""Un Turno en Modo push-to-talk: pulsar abre el Turno del usuario y soltar lo cierra."""


async def test_pulsar_hablar_y_soltar_lleva_la_respuesta_del_llm_al_tts(voz):
    voz.stt.guion.append("hola qué tal")
    voz.llm.guion.append("Hola. Todo bien por aquí.")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.tts.textos == ["Hola.", "Todo bien por aquí."])

    assert voz.peticiones_llm[-1]["messages"][-1] == {"role": "user", "content": "hola qué tal"}


async def test_el_historial_guarda_el_turno_del_usuario_y_el_del_asistente(voz):
    voz.stt.guion.append("hola qué tal")
    voz.llm.guion.append("Hola. Todo bien por aquí.")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.historial == [
        {"role": "user", "content": "hola qué tal"},
        {"role": "assistant", "content": "Hola. Todo bien por aquí."},
    ]
