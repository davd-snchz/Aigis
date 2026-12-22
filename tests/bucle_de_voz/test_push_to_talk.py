"""Un Turno en Modo push-to-talk: pulsar abre el Turno del usuario y soltar lo cierra."""


async def test_pulsar_hablar_y_soltar_lleva_la_respuesta_del_llm_al_tts(voz):
    voz.stt.script.append("hola qué tal")
    voz.llm.script.append("Hola. Todo bien por aquí.")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.tts.texts == ["Hola.", "Todo bien por aquí."])

    assert voz.peticiones_llm[-1]["messages"][-1] == {"role": "user", "content": "hola qué tal"}


async def test_el_historial_guarda_el_turno_del_usuario_y_el_del_asistente(voz):
    voz.stt.script.append("hola qué tal")
    voz.llm.script.append("Hola. Todo bien por aquí.")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.historial == [
        {"role": "user", "content": "hola qué tal"},
        {"role": "assistant", "content": "Hola. Todo bien por aquí."},
    ]


async def test_pulsar_y_soltar_sin_voz_no_genera_turno_ni_respuesta(voz):
    voz.stt.script.append("")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.mensajes_al_cliente("user-stopped-speaking"))
    await voz.durante(0.3)

    assert voz.historial == []
    assert voz.peticiones_llm == []
    assert voz.tts.texts == []
