"""La Persona llega al LLM con el nombre del producto en el hueco `{nombre}`."""

import tomllib
from pathlib import Path

from tests.bucle_de_voz.costura import Costura

RAIZ = Path(__file__).parents[2]


async def test_el_llm_recibe_el_prompt_de_la_persona_con_el_nombre_del_producto(config_de_prueba):
    config_de_prueba.prompt = (
        "Eres {nombre}. Si te preguntan quién eres, di que eres {nombre}.\n"
        'Nunca escribas JSON como {"clave": 1}.\n'
    )
    config_de_prueba.datos["nombre_producto"] = "Eclipse"

    async with Costura(config_de_prueba.cargar()) as voz:
        voz.stt.guion.append("¿quién eres?")
        await voz.pulsar()
        await voz.soltar()
        await voz.esperar(lambda: voz.peticiones_llm)

    assert voz.peticiones_llm[0]["messages"][0] == {
        "role": "system",
        "content": "Eres Eclipse. Si te preguntan quién eres, di que eres Eclipse.\n"
        'Nunca escribas JSON como {"clave": 1}.',
    }


async def test_con_la_configuracion_versionada_se_presenta_como_eclipse(config_de_prueba):
    config_de_prueba.prompt = (RAIZ / "persona" / "prompt.txt").read_text()
    versionado = tomllib.loads((RAIZ / "config.toml").read_text())
    config_de_prueba.datos["nombre_producto"] = versionado["nombre_producto"]

    async with Costura(config_de_prueba.cargar()) as voz:
        voz.stt.guion.append("¿quién eres?")
        await voz.pulsar()
        await voz.soltar()
        await voz.esperar(lambda: voz.peticiones_llm)

    sistema = voz.peticiones_llm[0]["messages"][0]["content"]
    assert sistema.startswith("Eres Eclipse, una asistente de voz")
    assert "te presentas como Eclipse." in sistema
