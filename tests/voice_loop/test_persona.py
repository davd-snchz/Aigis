"""The Persona reaches the LLM with the product name in the `{nombre}` placeholder."""

import tomllib
from pathlib import Path

from tests.voice_loop.seam import Seam

ROOT = Path(__file__).parents[2]


async def test_the_llm_receives_the_persona_prompt_with_the_product_name(test_config):
    test_config.prompt = (
        "Eres {nombre}. Si te preguntan quién eres, di que eres {nombre}.\n"
        'Nunca escribas JSON como {"clave": 1}.\n'
    )
    test_config.data["product_name"] = "Eclipse"

    async with Seam(test_config.load()) as voice:
        voice.stt.script.append("¿quién eres?")
        await voice.press()
        await voice.release()
        await voice.wait_until(lambda: voice.llm_requests)

    assert voice.llm_requests[0]["messages"][0] == {
        "role": "system",
        "content": "Eres Eclipse. Si te preguntan quién eres, di que eres Eclipse.\n"
        'Nunca escribas JSON como {"clave": 1}.',
    }


async def test_with_the_versioned_config_it_introduces_itself_as_eclipse(test_config):
    test_config.prompt = (ROOT / "persona" / "prompt.txt").read_text()
    versioned = tomllib.loads((ROOT / "config.toml").read_text())
    test_config.data["product_name"] = versioned["product_name"]

    async with Seam(test_config.load()) as voice:
        voice.stt.script.append("¿quién eres?")
        await voice.press()
        await voice.release()
        await voice.wait_until(lambda: voice.llm_requests)

    system = voice.llm_requests[0]["messages"][0]["content"]
    assert system.startswith("Eres Eclipse, una asistente de voz")
    assert "te presentas como Eclipse." in system
