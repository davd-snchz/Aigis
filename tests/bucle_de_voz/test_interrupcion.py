"""La Interrupción: el usuario puede cortar al asistente siempre."""

from eclipse.adaptadores.falsos import LlamadaATool


async def _hablando(voz, respuesta: str, segundos: float):
    """Un Turno cuya respuesta lleva `segundos` sonando."""
    voz.tts.segundos_por_palabra = 0.2
    voz.stt.guion.append("cuéntame algo")
    voz.llm.guion.append(respuesta)
    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: "hablando" in voz.estados)
    await voz.durante(segundos)


async def test_pulsar_mientras_habla_deja_su_turno_con_solo_lo_dicho_y_la_marca_de_corte(voz):
    await _hablando(voz, "Primera frase. Segunda frase, que ya no llega a decirse.", 0.6)
    voz.stt.guion.append("para")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) >= 3)

    assert voz.historial[:3] == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
        {"role": "user", "content": "para"},
    ]


async def _pensando(voz):
    """Un Turno cuya respuesta el LLM ha empezado a generar, sin que haya sonado nada."""
    voz.llm.retraso_entre_trozos = 0.3
    voz.stt.guion.append("cuéntame algo")
    voz.llm.guion.append("Una respuesta que nunca llega a decirse.")
    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.peticiones_llm)
    await voz.durante(0.5)  # ya ha generado «Una»


async def test_pulsar_mientras_piensa_une_lo_nuevo_al_turno_anterior_sin_rastro_de_la_respuesta(
    voz,
):
    await _pensando(voz)
    voz.llm.retraso_entre_trozos = 0.01
    voz.stt.guion.append("sobre Madrid")
    voz.llm.guion.append("Madrid es la capital.")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.historial) == 2)

    assert voz.historial == [
        {"role": "user", "content": "cuéntame algo sobre Madrid"},
        {"role": "assistant", "content": "Madrid es la capital."},
    ]
    assert voz.peticiones_llm[-1]["messages"][1:] == [
        {"role": "user", "content": "cuéntame algo sobre Madrid"}
    ]
    assert voz.tts.textos == ["Madrid es la capital."]


async def test_pulsar_y_soltar_sin_voz_mientras_habla_solo_lo_calla(voz):
    await _hablando(voz, "Primera frase. Segunda frase, que ya no llega a decirse.", 0.6)
    voz.stt.guion.append("")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.estados[-1] == "reposo")
    await voz.durante(0.5)

    assert voz.historial == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
    ]
    assert len(voz.peticiones_llm) == 1


async def test_callar_mientras_habla_lo_calla_con_la_marca_de_corte(voz):
    await _hablando(voz, "Primera frase. Segunda frase, que ya no llega a decirse.", 0.6)

    await voz.mensaje_cliente("callar")
    await voz.esperar(lambda: voz.estados[-1] == "reposo")
    await voz.durante(0.5)

    assert voz.historial == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
    ]
    assert len(voz.peticiones_llm) == 1


async def test_callar_mientras_piensa_descarta_la_respuesta_sin_rastro(voz):
    await _pensando(voz)

    await voz.mensaje_cliente("callar")
    await voz.esperar(lambda: voz.estados[-1] == "reposo")
    await voz.durante(1.0)

    assert voz.historial == [{"role": "user", "content": "cuéntame algo"}]
    assert voz.tts.textos == []
    assert len(voz.peticiones_llm) == 1


async def test_callar_en_reposo_no_hace_nada(voz):
    await voz.mensaje_cliente("callar")
    await voz.durante(0.3)

    assert voz.historial == []
    assert voz.peticiones_llm == []
    assert voz.estados == []


async def _con_tool(voz) -> list[dict]:
    """Registra una tool en el LLM; devuelve la lista de sus llamadas."""
    llamadas = []

    async def consultar_hora(params):
        llamadas.append(params.arguments)
        await params.result_callback({"hora": "12:00"})

    voz.llm.register_function("consultar_hora", consultar_hora)
    return llamadas


async def test_sin_interrumpir_la_tool_call_se_ejecuta(voz):
    llamadas = await _con_tool(voz)
    voz.stt.guion.append("qué hora es")
    voz.llm.guion += [LlamadaATool("consultar_hora", {"zona": "Madrid"}), "Son las doce."]

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.tts.textos == ["Son las doce."])

    assert llamadas == [{"zona": "Madrid"}]


async def test_interrumpir_descarta_la_tool_call_que_aun_no_se_ha_ejecutado(voz):
    llamadas = await _con_tool(voz)
    voz.llm.retraso_entre_trozos = 0.3
    voz.stt.guion.append("qué hora es")
    voz.llm.guion.append(LlamadaATool("consultar_hora", {"zona": "Madrid"}))
    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: voz.peticiones_llm)
    await voz.durante(0.4)  # ya ha llegado el nombre de la tool; los argumentos aún no

    await voz.mensaje_cliente("callar")
    await voz.durante(1.0)

    assert llamadas == []
    assert voz.historial == [{"role": "user", "content": "qué hora es"}]
    assert len(voz.peticiones_llm) == 1


def _avisos(voz, tipo: str) -> list[dict]:
    return [d for d in voz.mensajes_al_cliente("server-message") if d.get("tipo") == tipo]


async def test_el_cliente_recibe_el_turno_cortado_con_solo_lo_dicho(voz):
    await _hablando(voz, "Primera frase. Segunda frase, que ya no llega a decirse.", 0.6)

    await voz.mensaje_cliente("callar")
    await voz.esperar(lambda: _avisos(voz, "corte"))

    assert _avisos(voz, "corte") == [{"tipo": "corte", "texto": "Primera frase.—"}]


async def test_la_respuesta_cortada_mientras_piensa_no_llega_al_cliente(voz):
    await _pensando(voz)

    await voz.mensaje_cliente("callar")
    await voz.esperar(lambda: voz.estados[-1] == "reposo")
    await voz.durante(0.5)

    assert voz.tts.textos == []
    assert voz.mensajes_al_cliente("bot-output") == []


async def test_el_cliente_sabe_que_no_llego_a_decirse_nada_si_se_corta_la_primera_frase(voz):
    await _hablando(voz, "Una primera frase bastante larga que no llega a terminar.", 0.3)

    await voz.mensaje_cliente("callar")
    await voz.esperar(lambda: _avisos(voz, "corte"))

    assert _avisos(voz, "corte") == [{"tipo": "corte", "texto": ""}]
    assert voz.historial == [{"role": "user", "content": "cuéntame algo"}]


async def test_el_cliente_sabe_que_el_turno_del_usuario_se_ha_unido_al_anterior(voz):
    await _pensando(voz)
    voz.stt.guion.append("sobre Madrid")

    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: _avisos(voz, "union"))

    assert _avisos(voz, "union") == [{"tipo": "union", "texto": "cuéntame algo sobre Madrid"}]


async def test_un_turno_tras_una_respuesta_no_se_une(voz):
    voz.stt.guion += ["hola", "adiós"]
    voz.llm.guion += ["Hola.", "Adiós."]
    for turnos in (2, 4):
        await voz.pulsar()
        await voz.soltar()
        await voz.esperar(lambda: len(voz.historial) == turnos and voz.estados[-1] == "reposo")

    assert _avisos(voz, "union") == []
