"""Dispositivo activo: una conexión nueva sustituye a la anterior.

Costura 2: el backend en marcha con los servidores de modelos falsos y dos
dispositivos WebRTC. Hay una sola conversación: el historial y las
Delegaciones son del proceso, no de la conexión.
"""

from tests.backend.backend import backend_en_marcha, esperar_hasta


async def en_reposo(backend):
    dispositivo = await backend.conectar_dispositivo()
    await backend.esperar_estado("despierto")
    await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"])
    return dispositivo


async def turno(instalacion, dispositivo, frase: str, *, respuestas: int):
    instalacion.crear_fichero("control/parakeet-server.texto", frase)
    dispositivo.pulsar()
    await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["escuchando"])
    dispositivo.soltar()
    await esperar_hasta(
        lambda: len(instalacion.registro("chat")) == respuestas
        and dispositivo.estados()[-1:] == ["reposo"]
    )


async def test_el_dispositivo_que_se_conecta_sigue_la_misma_conversacion(instalacion):
    instalacion.crear_fichero("control/llama-server.respuesta", "Hola.")
    async with backend_en_marcha(instalacion) as backend:
        pc = await en_reposo(backend)
        await turno(instalacion, pc, "me llamo Ana", respuestas=1)

        movil = await en_reposo(backend)
        await turno(instalacion, movil, "cómo me llamo", respuestas=2)

    peticion = instalacion.registro("chat")[-1]
    turnos = [(m["role"], m["content"].strip()) for m in peticion["messages"][1:]]
    assert turnos == [
        ("user", "me llamo Ana"),
        ("assistant", "Hola."),
        ("user", "cómo me llamo"),
    ]


def avisos_de_otro_dispositivo(dispositivo) -> list:
    return [m for m in dispositivo.mensajes_rtvi("server-message") if m.get("tipo") == "otro_dispositivo"]


async def test_el_dispositivo_anterior_recibe_el_aviso_y_se_desconecta(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        pc = await en_reposo(backend)

        movil = await en_reposo(backend)

        await esperar_hasta(lambda: pc.conexion_cerrada())
        assert avisos_de_otro_dispositivo(pc) == [{"tipo": "otro_dispositivo"}]
        assert avisos_de_otro_dispositivo(movil) == []
        assert not movil.conexion_cerrada()
        assert (await backend.estado())["estado"] == "despierto"
