"""Lo que la app recibe por RTVI durante un Turno."""


async def test_el_cliente_recibe_la_transcripcion_del_turno_del_usuario(voz):
    voz.stt.guion.append("hola qué tal")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.mensajes_al_cliente("user-transcription"))

    [transcripcion] = voz.mensajes_al_cliente("user-transcription")
    assert transcripcion["text"] == "hola qué tal"
    assert transcripcion["final"] is True

