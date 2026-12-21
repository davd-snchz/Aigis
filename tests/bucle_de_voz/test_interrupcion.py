"""La Interrupción: el usuario puede cortar al asistente siempre."""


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
