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


async def test_hablar_encima_del_asistente_lo_interrumpe_con_la_marca_de_corte(voz):
    await _manos_libres(voz)
    voz.tts.segundos_por_palabra = 0.2
    voz.llm.guion.append("Primera frase. Segunda frase, que ya no llega a decirse.")
    await voz.decir("cuéntame algo")
    await voz.esperar(lambda: "hablando" in voz.estados)
    await voz.durante(0.6)

    await voz.decir("para")
    await voz.esperar(lambda: len(voz.historial) >= 3)

    assert voz.historial[:3] == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
        {"role": "user", "content": "para"},
    ]


async def _hablar_al_aire(voz):
    """Habla al micro sin que nadie lo transcriba."""
    await voz.empezar_a_hablar()
    await voz.durante(0.4)
    await voz.dejar_de_hablar()
    await voz.durante(0.5)


async def test_en_push_to_talk_hablar_sin_pulsar_no_es_un_turno(voz):
    await _hablar_al_aire(voz)

    assert voz.estados == []
    assert voz.historial == []


async def test_volver_a_push_to_talk_sin_reconectar_para_el_detector(voz):
    await _manos_libres(voz)
    await voz.mensaje_cliente("modo", {"modo": "push_to_talk"})

    await _hablar_al_aire(voz)
    assert voz.historial == []

    voz.stt.guion.append("ahora sí")
    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2)
    assert voz.historial[0] == {"role": "user", "content": "ahora sí"}


async def test_en_manos_libres_pulsar_no_abre_un_turno(voz):
    await _manos_libres(voz)

    await voz.pulsar()
    await voz.soltar()
    await voz.durante(0.5)

    assert voz.estados == []


async def test_un_segmento_sin_palabras_cierra_el_turno_enseguida_y_sin_respuesta(voz):
    await _manos_libres(voz)

    await voz.decir("")  # una tos
    await voz.esperar(lambda: voz.estados == ["escuchando", "reposo"], timeout=1.5)

    assert voz.historial == []
    assert voz.peticiones_llm == []
