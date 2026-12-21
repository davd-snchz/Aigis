"""Tecla global de push-to-talk: los endpoints locales de pulsar y soltar.

Costura 2: el backend en marcha con los servidores de modelos falsos. La tecla
actúa sobre el Dispositivo activo, aunque la app no tenga el foco: el
dispositivo no manda ni pulsar ni soltar.
"""

from tests.backend.backend import backend_en_marcha, esperar_hasta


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
