"""Push-to-talk de punta a punta con los adaptadores reales.

Costura 2: el backend en marcha con los servidores de modelos falsos, que
hablan la API de los reales (parakeet-server, llama-server y tts-server), y un
dispositivo WebRTC que pulsa, habla y suelta.
"""

import asyncio

from aigis.servidores import VOZ_PERSONA
from tests.backend.backend import backend_en_marcha, esperar_hasta


async def turno(instalacion, backend):
    dispositivo = await backend.conectar_dispositivo()
    await backend.esperar_estado("despierto")
    await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"])
    dispositivo.pulsar()
    await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["escuchando"])
    dispositivo.soltar()
    return dispositivo


async def test_al_soltar_el_cliente_recibe_la_frase_transcrita(instalacion):
    instalacion.config["llm"] = {"tipo": "falso"}
    instalacion.config["tts"] = {"tipo": "falso"}
    instalacion.crear_fichero("control/parakeet-server.texto", "hola qué tal")
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await turno(instalacion, backend)
        await esperar_hasta(lambda: dispositivo.mensajes_rtvi("user-transcription"))

    [transcripcion] = dispositivo.mensajes_rtvi("user-transcription")
    assert transcripcion["text"] == "hola qué tal"
    [peticion] = instalacion.registro("transcripcion")
    assert peticion["formato"] == "wav"


async def test_la_respuesta_del_llm_se_oye_con_la_voz_de_la_persona(instalacion):
    instalacion.crear_fichero("control/parakeet-server.texto", "hola qué tal")
    instalacion.crear_fichero("control/llama-server.respuesta", "Hola. Todo bien por aquí.")
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await turno(instalacion, backend)
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"] and len(instalacion.registro("habla")) == 2)

    [peticion] = instalacion.registro("chat")
    assert peticion["messages"][0]["role"] == "system"
    assert peticion["messages"][-1] == {"role": "user", "content": "hola qué tal"}
    assert peticion["stream"] is True
    habla = instalacion.registro("habla")
    assert [h["input"] for h in habla] == ["Hola.", "Todo bien por aquí."]
    assert all(h["voice"] == VOZ_PERSONA and h["response_format"] == "pcm" for h in habla)
    assert dispositivo.estados()[-3:] == ["pensando", "hablando", "reposo"]
    assert dispositivo.muestras_con_sonido > 0


async def test_mientras_despierta_pulsar_y_hablar_no_hacen_nada(instalacion):
    instalacion.crear_fichero("control/parakeet-server.texto", "hola qué tal")
    instalacion.controlar("llama-server", "cargando")
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["despertando"])
        await esperar_hasta(lambda: dispositivo._canal.readyState == "open")
        dispositivo.pulsar()
        await asyncio.sleep(0.3)
        dispositivo.soltar()
        await asyncio.sleep(0.5)

        assert instalacion.registro("transcripcion") == []
        assert dispositivo.estados()[-1:] == ["despertando"]


async def test_pulsar_estando_dormido_despierta(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await backend.http.post("/api/dormir")
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["dormido"])

        dispositivo.pulsar()

        await backend.esperar_estado("despierto")
