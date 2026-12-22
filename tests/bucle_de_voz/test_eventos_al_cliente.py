"""Lo que la app recibe por RTVI durante un Turno."""


async def test_el_cliente_recibe_la_transcripcion_del_turno_del_usuario(voz):
    voz.stt.script.append("hola qué tal")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.mensajes_al_cliente("user-transcription"))

    [transcripcion] = voz.mensajes_al_cliente("user-transcription")
    assert transcripcion["text"] == "hola qué tal"
    assert transcripcion["final"] is True


async def test_el_cliente_recibe_el_estado_escuchando_pensando_hablando_y_reposo(voz):
    voz.stt.script.append("hola qué tal")
    voz.llm.script.append("Hola.")

    await voz.pulsar()
    await voz.esperar(lambda: voz.estados == ["escuchando"])
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2 and voz.estados[-1] == "reposo")

    assert voz.estados == ["escuchando", "pensando", "hablando", "reposo"]


async def test_pulsar_y_soltar_sin_voz_vuelve_a_reposo_sin_pasar_por_pensando(voz):
    voz.stt.script.append("")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.estados[-1:] == ["reposo"])

    assert voz.estados == ["escuchando", "reposo"]
