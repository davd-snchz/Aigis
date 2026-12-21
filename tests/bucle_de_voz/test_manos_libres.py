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
