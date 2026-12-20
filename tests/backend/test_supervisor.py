"""Supervisor de servidores de modelos: Dormido, despertando, despierto y avería.

Costura 2: el backend en marcha, con servidores de modelos falsos lanzados
como binarios desde `servidor`, visto por su API HTTP y por un dispositivo
WebRTC. El tiempo de los temporizadores lo controla el test.
"""

import asyncio
import base64

from aigis.servidores import VOZ_PERSONA
from tests.backend.backend import backend_en_marcha, esperar_hasta


async def test_al_arrancar_esta_dormido_y_no_lanza_ningun_servidor(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        estado = await backend.estado()

    assert estado["estado"] == "dormido"
    assert estado["acepta_voz"] is False
    assert instalacion.registro("arranque") == []


SERVIDORES = ("llama-server", "parakeet-server", "tts-server")


def arrancados(instalacion) -> set[str]:
    return {e["servidor"] for e in instalacion.registro("arranque")}


async def test_conectar_un_dispositivo_lanza_los_tres_servidores_a_la_vez(instalacion):
    for servidor in SERVIDORES:
        instalacion.controlar(servidor, "cargando")
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()

        await esperar_hasta(lambda: arrancados(instalacion) == set(SERVIDORES))
        assert (await backend.estado())["estado"] == "despertando"


async def test_registra_la_voz_de_la_persona_cuando_los_tres_estan_listos(instalacion):
    instalacion.controlar("llama-server", "cargando")
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await esperar_hasta(lambda: arrancados(instalacion) == set(SERVIDORES))
        await asyncio.sleep(0.3)  # tiempo de sobra para que se registre antes de tiempo
        assert instalacion.registro("voz") == []
        assert (await backend.estado())["estado"] == "despertando"

        instalacion.controlar("llama-server", "cargando", activo=False)
        await backend.esperar_estado("despierto")

    [registro] = instalacion.registro("voz")
    assert registro["servidor"] == "tts-server"
    assert registro["voz"]["name"] == VOZ_PERSONA
    assert registro["voz"]["ref_text"] == "Hola, ¿qué tal?"
    assert base64.b64decode(registro["voz"]["wav_b64"]) == b"RIFF"
