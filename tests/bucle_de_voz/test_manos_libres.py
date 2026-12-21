"""Modo manos libres: el detector de voz y el de turnos deciden, sin pulsar nada."""


async def _manos_libres(voz):
    await voz.mensaje_cliente("modo", {"modo": "manos_libres"})


async def test_en_manos_libres_hablar_y_terminar_la_frase_es_un_turno(voz):
    await _manos_libres(voz)
    voz.llm.guion.append("Hola. Todo bien por aquí.")

    await voz.decir("hola qué tal")
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.historial == [
        {"role": "user", "content": "hola qué tal"},
        {"role": "assistant", "content": "Hola. Todo bien por aquí."},
    ]


async def test_una_pausa_a_mitad_de_frase_no_cierra_el_turno(voz):
    await _manos_libres(voz)
    voz.detector_de_turno.veredictos += [False, True]
    voz.llm.guion.append("Mañana hace sol.")

    await voz.decir("qué tiempo hará")
    await voz.durante(1.0)
    assert voz.peticiones_llm == []

    await voz.decir("mañana en Madrid")
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.historial == [
        {"role": "user", "content": "qué tiempo hará mañana en Madrid"},
        {"role": "assistant", "content": "Mañana hace sol."},
    ]


async def test_el_texto_del_usuario_llega_al_terminar_cada_segmento(voz):
    await _manos_libres(voz)
    voz.detector_de_turno.veredictos += [False, True]

    await voz.decir("qué tiempo hará")
    await voz.esperar(lambda: voz.mensajes_al_cliente("user-transcription"))

    assert voz.peticiones_llm == []
    assert [t["text"] for t in voz.mensajes_al_cliente("user-transcription")] == ["qué tiempo hará"]
