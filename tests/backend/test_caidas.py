"""Caídas de los servidores de modelos: reinicios con backoff y avería.

Costura 2, como `test_supervisor.py`: el backend en marcha con servidores de
modelos falsos, que el test hace caer (matándolos) o colgar. El tiempo del
backoff y de la ventana de caídas lo controla el test.
"""

import asyncio
import os
import signal

from tests.backend.backend import backend_en_marcha, esperar_hasta


def arranques_de(instalacion, servidor: str) -> list[dict]:
    return [e for e in instalacion.registro("arranque") if e["servidor"] == servidor]


def matar(instalacion, servidor: str) -> None:
    """El servidor se cae: muere sin que nadie se lo pida."""
    os.kill(arranques_de(instalacion, servidor)[-1]["pid"], signal.SIGKILL)


async def test_si_un_servidor_muere_se_reinicia_con_backoff_pasando_por_despertando(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")

        matar(instalacion, "llama-server")
        await backend.esperar_estado("despertando")
        await esperar_hasta(backend.reloj.hay_esperas)
        await asyncio.sleep(0.3)
        assert len(arranques_de(instalacion, "llama-server")) == 1, "espera el backoff"

        backend.reloj.avanzar(1)
        await backend.esperar_estado("despierto")
        assert len(arranques_de(instalacion, "llama-server")) == 2
        assert len(arranques_de(instalacion, "tts-server")) == 1, "los demás siguen"
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"])

    assert dispositivo.estados() == ["dormido", "despertando", "reposo", "despertando", "reposo"]


async def test_tras_reiniciar_el_tts_la_voz_se_vuelve_a_registrar(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")

        matar(instalacion, "tts-server")
        await backend.esperar_estado("despertando")
        await esperar_hasta(backend.reloj.hay_esperas)
        backend.reloj.avanzar(1)
        await backend.esperar_estado("despierto")

    primero, segundo = arranques_de(instalacion, "tts-server")
    assert [v["pid"] for v in instalacion.registro("voz")] == [primero["pid"], segundo["pid"]]


async def test_si_se_reinicia_otro_servidor_la_voz_no_se_vuelve_a_registrar(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")

        matar(instalacion, "parakeet-server")
        await backend.esperar_estado("despertando")
        await esperar_hasta(backend.reloj.hay_esperas)
        backend.reloj.avanzar(1)
        await backend.esperar_estado("despierto")

    assert len(instalacion.registro("voz")) == 1
