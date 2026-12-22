"""Conversaciones largas: el historial se recorta para caber en el contexto del LLM."""

import pytest

from eclipse.contexto import tokens_estimados
from eclipse.thresholds import RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA
from tests.bucle_de_voz.costura import Costura

CONTEXTO_DE_PRUEBA = 1000
"""Tokens de contexto del LLM en estos tests: caben pocos Turnos."""


def _frase(turno: int, quien: str) -> str:
    """Una frase de unas 30 palabras, distinta en cada Turno."""
    return f"{quien} {turno}: " + " ".join(["palabra"] * 30) + "."


async def _turno(voz, n: int):
    """Un Turno del usuario y la respuesta del asistente, hasta que quedan en el historial."""
    voz.stt.guion.append(_frase(n, "usuario"))
    voz.llm.guion.append(_frase(n, "asistente"))
    peticiones = len(voz.peticiones_llm)
    await voz.pulsar()
    await voz.soltar()
    await voz.esperar(lambda: len(voz.peticiones_llm) > peticiones)
    await voz.esperar(
        lambda: voz.historial and voz.historial[-1] == {
            "role": "assistant", "content": _frase(n, "asistente")
        }
    )


async def _conversacion(config_de_prueba, turnos: int, contexto: int = CONTEXTO_DE_PRUEBA):
    config_de_prueba.datos["llm"]["contexto"] = contexto
    async with Costura(config_de_prueba.cargar()) as voz:
        voz.tts.segundos_por_palabra = 0.001
        voz.llm.retraso_entre_trozos = 0
        for n in range(1, turnos + 1):
            await _turno(voz, n)
    return voz


async def test_tras_muchos_turnos_el_contexto_enviado_no_pasa_del_limite(config_de_prueba):
    voz = await _conversacion(config_de_prueba, turnos=30)

    assert len(voz.peticiones_llm) == 30
    for peticion in voz.peticiones_llm:
        assert tokens_estimados(peticion["messages"]) <= CONTEXTO_DE_PRUEBA
    # El último Turno sigue llegando entero al LLM.
    assert voz.peticiones_llm[-1]["messages"][-1] == {
        "role": "user", "content": _frase(30, "usuario")
    }


@pytest.mark.parametrize("contexto", [1220, 1280, 1340])
async def test_las_tools_tambien_cuentan_y_la_respuesta_sigue_cabiendo(config_de_prueba, contexto):
    voz = await _conversacion(config_de_prueba, turnos=10, contexto=contexto)

    for peticion in voz.peticiones_llm:
        assert peticion["tools"]
        ocupado = tokens_estimados(peticion["messages"]) + tokens_estimados(peticion["tools"])
        assert ocupado + RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA <= contexto


async def test_el_system_prompt_sigue_siendo_el_primer_mensaje_tras_recortar(config_de_prueba):
    config_de_prueba.prompt = "Eres {nombre}, una asistente de voz."

    voz = await _conversacion(config_de_prueba, turnos=10)

    ultima = voz.peticiones_llm[-1]["messages"]
    assert {"role": "user", "content": _frase(1, "usuario")} not in ultima  # hubo recorte
    assert ultima[0] == {"role": "system", "content": "Eres Producto, una asistente de voz."}
    assert [m["role"] for m in ultima].count("system") == 1


async def test_se_descartan_primero_los_turnos_mas_antiguos_y_ninguno_queda_partido(
    config_de_prueba,
):
    turnos = 10
    voz = await _conversacion(config_de_prueba, turnos=turnos)

    conversacion = []
    for n in range(1, turnos + 1):
        conversacion += [
            {"role": "user", "content": _frase(n, "usuario")},
            {"role": "assistant", "content": _frase(n, "asistente")},
        ]
    historial = voz.peticiones_llm[-1]["messages"][1:]
    hasta_el_ultimo_turno = conversacion[:-1]
    assert len(historial) < len(hasta_el_ultimo_turno)  # hubo recorte
    # Lo que queda es el final de la conversación, mensaje a mensaje y empezando
    # por un Turno del usuario: falta lo más antiguo y nada está cortado.
    assert historial == hasta_el_ultimo_turno[-len(historial) :]
    assert historial[0]["role"] == "user"
    # Y el historial que se guarda también queda recortado así.
    assert voz.historial == conversacion[-len(voz.historial) :]
    assert voz.historial[0]["role"] == "user"
