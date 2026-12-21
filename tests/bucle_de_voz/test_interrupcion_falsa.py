"""La Interrupción falsa: en manos libres, una tos o un eco no le cuestan la respuesta al usuario."""

RESPUESTA = (
    "Primera frase, que dura un rato. Segunda frase, que también dura. "
    "Tercera frase, algo más larga que las otras. Cuarta frase, y se acaba."
)
"""Unos cinco segundos de voz con el TTS falso a 0,2 s por palabra."""


def _avisos(voz, tipo: str) -> list[dict]:
    return [
        datos
        for datos in voz.mensajes_al_cliente("server-message")
        if datos.get("tipo") == tipo
    ]


async def _hablando_en_manos_libres(voz, respuesta: str = RESPUESTA):
    """El asistente lleva un momento hablando, en manos libres."""
    await voz.mensaje_cliente("modo", {"modo": "manos_libres"})
    voz.tts.segundos_por_palabra = 0.2
    voz.llm.guion.append(respuesta)
    await voz.decir("cuéntame algo")
    await voz.esperar(lambda: "hablando" in voz.estados)
    await voz.durante(0.2)


async def test_voz_mientras_habla_avisa_de_una_posible_interrupcion_y_el_asistente_sigue(voz):
    await _hablando_en_manos_libres(voz)

    await voz.empezar_a_hablar()
    await voz.esperar(lambda: _avisos(voz, "posible_interrupcion"))
    await voz.durante(0.8)

    assert _avisos(voz, "posible_interrupcion") == [
        {"tipo": "posible_interrupcion", "ganancia": 0.2}
    ]
    assert voz.estados[-1] == "hablando"
    assert _avisos(voz, "corte") == []


async def test_una_palabra_del_stt_confirma_la_interrupcion_y_el_turno_acaba_en_la_marca_de_corte(
    voz,
):
    await _hablando_en_manos_libres(voz, "Primera frase. Segunda frase, que ya no llega a decirse.")
    voz.llm.guion.append("Vale, me callo.")

    await voz.decir("para")
    await voz.esperar(lambda: len(voz.historial) == 4, timeout=3)

    assert voz.historial == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Primera frase.—"},
        {"role": "user", "content": "para"},
        {"role": "assistant", "content": "Vale, me callo."},
    ]


async def test_hablar_seguido_el_tope_de_voz_continua_confirma_la_interrupcion_sin_palabras(voz):
    await _hablando_en_manos_libres(voz)

    await voz.empezar_a_hablar()
    await voz.esperar(lambda: _avisos(voz, "posible_interrupcion"))
    await voz.durante(1.2)
    assert _avisos(voz, "corte") == []

    await voz.esperar(lambda: _avisos(voz, "corte"), timeout=0.6)
    assert voz.estados[-1] == "escuchando"
    assert voz.historial[1]["content"].endswith("—")


async def test_un_segmento_sin_palabras_recupera_el_volumen_y_el_asistente_acaba_su_respuesta(voz):
    await _hablando_en_manos_libres(voz)

    await voz.decir("")  # una tos
    await voz.esperar(lambda: _avisos(voz, "recuperar_volumen"))
    assert voz.estados[-1] == "hablando"

    await voz.esperar(lambda: voz.estados[-1] == "reposo", timeout=8)
    assert voz.historial == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": RESPUESTA},
    ]
    assert _avisos(voz, "corte") == []
    assert len(voz.peticiones_llm) == 1


async def test_si_el_asistente_acaba_mientras_se_decide_su_turno_queda_entero_y_lo_dicho_es_un_turno(
    voz,
):
    await _hablando_en_manos_libres(voz, "Vale, ya está hecho.")
    voz.llm.guion.append("Claro, dime.")

    await voz.decir("y otra cosa", segundos=0.8)
    await voz.esperar(lambda: len(voz.historial) == 4)

    assert voz.historial == [
        {"role": "user", "content": "cuéntame algo"},
        {"role": "assistant", "content": "Vale, ya está hecho."},
        {"role": "user", "content": "y otra cosa"},
        {"role": "assistant", "content": "Claro, dime."},
    ]
    assert _avisos(voz, "corte") == []
    assert _avisos(voz, "recuperar_volumen") == [{"tipo": "recuperar_volumen"}]
