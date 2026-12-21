"""Tecla global de push-to-talk: los endpoints locales de pulsar y soltar.

Costura 2: el backend en marcha con los servidores de modelos falsos. La tecla
actúa sobre el Dispositivo activo, aunque la app no tenga el foco: el
dispositivo no manda ni pulsar ni soltar.
"""

import asyncio

from tests.backend.backend import backend_en_marcha, esperar_hasta
from tests.backend.cli import ejecutar_cli


async def en_reposo(backend):
    dispositivo = await backend.conectar_dispositivo()
    await backend.esperar_estado("despierto")
    await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"])
    return dispositivo


async def test_pulsar_y_soltar_la_tecla_producen_un_turno_en_el_dispositivo_activo(instalacion):
    instalacion.crear_fichero("control/llama-server.respuesta", "Hola.")
    async with backend_en_marcha(instalacion) as backend:
        pc = await en_reposo(backend)
        instalacion.crear_fichero("control/parakeet-server.texto", "qué hora es")

        (await backend.http.post("/api/pulsar")).raise_for_status()
        await esperar_hasta(lambda: pc.estados()[-1:] == ["escuchando"])
        (await backend.http.post("/api/soltar")).raise_for_status()
        await esperar_hasta(
            lambda: len(instalacion.registro("chat")) == 1 and pc.estados()[-1:] == ["reposo"]
        )

    peticion = instalacion.registro("chat")[0]
    assert [(m["role"], m["content"].strip()) for m in peticion["messages"][1:]] == [
        ("user", "qué hora es")
    ]
    assert pc.estados()[-4:] == ["escuchando", "pensando", "hablando", "reposo"]


def avisos_de_vaciar(dispositivo) -> list:
    return [
        m
        for m in dispositivo.mensajes_rtvi("server-message")
        if m.get("tipo") == "vaciar_reproduccion"
    ]


async def test_pulsar_la_tecla_pide_al_cliente_que_vacie_la_reproduccion(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        pc = await en_reposo(backend)

        (await backend.http.post("/api/pulsar")).raise_for_status()
        await esperar_hasta(lambda: avisos_de_vaciar(pc))
        (await backend.http.post("/api/soltar")).raise_for_status()
        await esperar_hasta(lambda: pc.estados()[-1:] == ["reposo"])

    assert avisos_de_vaciar(pc) == [{"tipo": "vaciar_reproduccion"}]


async def test_sin_dispositivo_activo_la_tecla_no_hace_nada_ni_despierta(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        for endpoint in ("/api/pulsar", "/api/soltar"):
            respuesta = await backend.http.post(endpoint)
            assert respuesta.status_code == 200
            assert respuesta.json() == {"dispositivo_activo": False}

        assert (await backend.estado())["estado"] == "dormido"
        assert instalacion.registro("arranque") == []


async def ptt(instalacion, accion: str):
    return await asyncio.to_thread(
        ejecutar_cli, "--config", str(instalacion.raiz / "config.toml"), "ptt", accion
    )


async def test_ptt_press_y_release_llaman_a_los_endpoints_de_la_tecla(instalacion):
    instalacion.crear_fichero("control/llama-server.respuesta", "Hola.")
    async with backend_en_marcha(instalacion) as backend:
        pc = await en_reposo(backend)
        instalacion.crear_fichero("control/parakeet-server.texto", "qué hora es")

        pulsar = await ptt(instalacion, "press")
        await esperar_hasta(lambda: pc.estados()[-1:] == ["escuchando"])
        soltar = await ptt(instalacion, "release")
        await esperar_hasta(lambda: len(instalacion.registro("chat")) == 1)

    assert (pulsar.codigo, soltar.codigo) == (0, 0), pulsar.texto + soltar.texto


async def test_ptt_sin_backend_solo_deja_el_error_en_el_log(instalacion):
    instalacion.con_puertos_libres()
    instalacion.escribir_config()

    salida = await ptt(instalacion, "press")

    assert salida.codigo == 1
    assert "No se pudo pulsar" in salida.texto
    assert "Traceback" not in salida.texto
