"""Dispositivo activo: una conexión nueva sustituye a la anterior.

Costura 2: el backend en marcha con los servidores de modelos falsos y dos
dispositivos WebRTC. Hay una sola conversación: el historial y las
Delegaciones son del proceso, no de la conexión.
"""

import asyncio
import json

from eclipse.thresholds import INACTIVIDAD_HASTA_DORMIR_S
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


def delegaciones(dispositivo) -> dict[str, dict]:
    """Cómo ve el dispositivo cada Delegación tras el último evento que le ha llegado."""
    vistas = {}
    for mensaje in dispositivo.mensajes_rtvi("server-message"):
        if mensaje.get("tipo") == "delegacion":
            vistas[mensaje["delegacion"]["id"]] = mensaje["delegacion"] | {"ultimo_evento": mensaje["evento"]}
    return vistas


def pedir_delegacion(instalacion, descripcion: str) -> None:
    instalacion.crear_fichero(
        "control/llama-server.tool",
        json.dumps(
            {"name": "delegar_tarea", "arguments": {"descripcion": descripcion, "encargo": f"{descripcion}, por favor"}}
        ),
    )


async def test_el_nuevo_dispositivo_activo_recibe_las_delegaciones_existentes(instalacion):
    instalacion.crear_fichero("control/llama-server.respuesta", "Vale, se lo pido.")
    async with backend_en_marcha(instalacion) as backend:
        pc = await en_reposo(backend)
        pedir_delegacion(instalacion, "revisar los logs")
        await turno(instalacion, pc, "pídele que revise los logs", respuestas=2)
        await esperar_hasta(lambda: [d["ultimo_evento"] for d in delegaciones(pc).values()] == ["anunciada"])

        movil = await en_reposo(backend)
        await esperar_hasta(lambda: delegaciones(movil))

    [vista] = delegaciones(movil).values()
    assert vista["descripcion"] == "revisar los logs"
    assert vista["estado"] == "terminada"
    assert vista["ultimo_evento"] == "anunciada"
    assert vista["resultado"] is not None
    assert vista["anunciada"] is True
    assert vista["agente"] == "Agente falso"
    [vista_en_el_pc] = delegaciones(pc).values()
    assert vista["arranque"] == vista_en_el_pc["arranque"] != ""


async def test_un_aviso_pendiente_suena_en_el_nuevo_dispositivo_activo(instalacion):
    instalacion.crear_fichero("control/llama-server.respuesta", "Vale, se lo pido.")
    async with backend_en_marcha(instalacion) as backend:
        pc = await en_reposo(backend)
        pedir_delegacion(instalacion, "revisar los logs")
        await turno(instalacion, pc, "pídele que revise los logs", respuestas=2)
        # El usuario vuelve a pulsar enseguida: en el PC no llega a haber Reposo para el aviso.
        pc.pulsar()
        await esperar_hasta(lambda: pc.estados()[-1:] == ["escuchando"])
        assert [d["ultimo_evento"] for d in delegaciones(pc).values()] == ["estado"]

        movil = await en_reposo(backend)
        await esperar_hasta(lambda: [d["ultimo_evento"] for d in delegaciones(movil).values()] == ["anunciada"])
        await esperar_hasta(lambda: movil.muestras_con_sonido > 0)

    aviso = instalacion.registro("chat")[2]["messages"][-1]
    assert "Aviso de una Delegación" in aviso["content"]
    assert [d["ultimo_evento"] for d in delegaciones(pc).values()] == ["estado"]


async def test_cambiar_de_dispositivo_no_pone_en_marcha_el_temporizador_de_dormir(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        pc = await en_reposo(backend)
        await en_reposo(backend)
        await esperar_hasta(lambda: pc.conexion_cerrada())
        await asyncio.sleep(0.2)

        backend.reloj.avanzar(INACTIVIDAD_HASTA_DORMIR_S)
        await asyncio.sleep(0.2)

        assert (await backend.estado())["estado"] == "despierto"
