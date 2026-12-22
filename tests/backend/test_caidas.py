"""Caídas de los servidores de modelos: reinicios con backoff y avería.

Costura 2, como `test_supervisor.py`: el backend en marcha con servidores de
modelos falsos, que el test hace caer (matándolos) o colgar. El tiempo del
backoff y de la ventana de caídas lo controla el test.
"""

import asyncio
import os
import signal

from eclipse import thresholds
from tests.backend.backend import backend_en_marcha, esperar_hasta, vivo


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


async def caer_y_reiniciar(backend, instalacion, servidor: str) -> None:
    """El servidor se cae y el test deja pasar el backoff hasta que vuelve."""
    matar(instalacion, servidor)
    await backend.esperar_estado("despertando")
    await esperar_hasta(backend.reloj.hay_esperas)
    backend.reloj.avanzar(5)  # más que cualquier backoff de dos caídas
    await backend.esperar_estado("despierto")


async def test_tras_tres_caidas_en_dos_minutos_entra_en_averia_con_el_motivo(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await caer_y_reiniciar(backend, instalacion, "llama-server")
        await caer_y_reiniciar(backend, instalacion, "llama-server")
        assert backend.reloj.ahora < 120

        matar(instalacion, "llama-server")
        await backend.esperar_estado("averia")

        estado = await backend.estado()
        assert "llm" in estado["motivo"]
        assert estado["acepta_voz"] is False
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["averia"])
        [averia] = [
            m["data"] for m in dispositivo.mensajes
            if m.get("type") == "server-message" and m["data"].get("estado") == "averia"
        ]  # fmt: skip
        assert averia["motivo"] == estado["motivo"]
        assert len(arranques_de(instalacion, "llama-server")) == 3, "no se relanza"
        await esperar_hasta(
            lambda: not any(vivo(e["pid"]) for e in instalacion.registro("arranque")),
        )


async def test_las_caidas_de_hace_mas_de_dos_minutos_no_cuentan(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await caer_y_reiniciar(backend, instalacion, "llama-server")
        await caer_y_reiniciar(backend, instalacion, "tts-server")
        backend.reloj.avanzar(120)

        await caer_y_reiniciar(backend, instalacion, "llama-server")

        assert (await backend.estado())["estado"] == "despierto"


async def averiar(backend, instalacion) -> None:
    await caer_y_reiniciar(backend, instalacion, "llama-server")
    await caer_y_reiniciar(backend, instalacion, "llama-server")
    matar(instalacion, "llama-server")
    await backend.esperar_estado("averia")


async def test_el_endpoint_de_reintentar_saca_de_la_averia(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await averiar(backend, instalacion)

        respuesta = await backend.http.post("/api/reintentar")

        assert respuesta.status_code == 200
        await backend.esperar_estado("despierto")
        assert (await backend.estado())["motivo"] is None
        assert len(arranques_de(instalacion, "tts-server")) == 2
        await caer_y_reiniciar(backend, instalacion, "llama-server")  # las caídas cuentan de cero


async def test_reconectar_un_dispositivo_saca_de_la_averia(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await averiar(backend, instalacion)

        await dispositivo.desconectar()
        await backend.conectar_dispositivo()

        await backend.esperar_estado("despierto")


async def test_un_timeout_del_adaptador_cuenta_como_caida(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        colgado = arranques_de(instalacion, "tts-server")[-1]["pid"]
        instalacion.controlar("tts-server", "cuelga")

        backend.supervisor.servidor_caido("tts", "el TTS no contestó a tiempo")

        await backend.esperar_estado("despertando")
        await esperar_hasta(lambda: not vivo(colgado))
        instalacion.controlar("tts-server", "cuelga", activo=False)
        await esperar_hasta(backend.reloj.hay_esperas)
        backend.reloj.avanzar(1)
        await backend.esperar_estado("despierto")
        assert len(arranques_de(instalacion, "tts-server")) == 2
        assert len(instalacion.registro("voz")) == 2


async def test_los_timeouts_del_adaptador_tambien_llevan_a_la_averia(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await caer_y_reiniciar(backend, instalacion, "llama-server")
        await caer_y_reiniciar(backend, instalacion, "llama-server")

        backend.supervisor.servidor_caido("llm", "el LLM no contestó a tiempo")

        await backend.esperar_estado("averia")
        assert "el LLM no contestó a tiempo" in (await backend.estado())["motivo"]


async def test_si_un_servidor_muere_mientras_despierta_tambien_se_reinicia(instalacion):
    instalacion.controlar("llama-server", "cargando")
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await esperar_hasta(lambda: arranques_de(instalacion, "llama-server"))

        matar(instalacion, "llama-server")
        await esperar_hasta(backend.reloj.hay_esperas)
        instalacion.controlar("llama-server", "cargando", activo=False)
        backend.reloj.avanzar(1)

        await backend.esperar_estado("despierto")
        assert len(arranques_de(instalacion, "llama-server")) == 2
        assert len(instalacion.registro("voz")) == 1


async def test_un_servidor_que_no_esta_listo_a_tiempo_al_despertar_cuenta_como_caida(
    instalacion, monkeypatch
):
    monkeypatch.setattr(thresholds, "PLAZO_PARA_ESTAR_LISTO_S", 0.5)
    instalacion.controlar("llama-server", "cuelga")
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await esperar_hasta(lambda: arranques_de(instalacion, "llama-server"))
        colgado = arranques_de(instalacion, "llama-server")[-1]["pid"]

        await esperar_hasta(lambda: not vivo(colgado))
        instalacion.controlar("llama-server", "cuelga", activo=False)
        await esperar_hasta(backend.reloj.hay_esperas)
        backend.reloj.avanzar(1)

        await backend.esperar_estado("despierto")
        assert len(arranques_de(instalacion, "llama-server")) == 2
