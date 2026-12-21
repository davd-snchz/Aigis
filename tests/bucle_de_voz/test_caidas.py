"""Si se cae un servidor de modelos a mitad de un Turno, ese Turno se pierde.

Lo avisa la conexión, que ve al supervisor salir de despierto; aquí se avisa
directamente al Bucle de voz.
"""


async def test_el_turno_en_curso_no_se_reanuda_y_el_historial_guarda_solo_lo_dicho(voz):
    voz.tts.segundos_por_palabra = 0.2
    voz.stt.guion.append("cuéntame algo")
    voz.llm.guion.append("Primera frase. Segunda frase, que ya no llega a decirse entera.")
    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: "hablando" in voz.estados)
    await voz.durante(0.6)  # «Primera frase.» ya ha sonado (0,4 s)

    await voz.bucle.perder_turno()
    await voz.esperar(lambda: voz.estados[-1] == "reposo")
    await voz.durante(0.5)

    usuario, asistente = voz.historial
    assert usuario == {"role": "user", "content": "cuéntame algo"}
    assert asistente["content"].startswith("Primera frase.")
    assert "Segunda" not in asistente["content"]
    assert len(voz.peticiones_llm) == 1
