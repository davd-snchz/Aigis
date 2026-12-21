"""Push-to-talk de punta a punta con los adaptadores reales.

Costura 2: el backend en marcha con los servidores de modelos falsos, que
hablan la API de los reales (parakeet-server, llama-server y tts-server), y un
dispositivo WebRTC que pulsa, habla y suelta.
"""

import asyncio

from aigis.adaptadores import llm, parakeet, qwentts
from aigis.servidores import VOZ_PERSONA
from aigis.umbrales import RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA
from tests.backend.backend import backend_en_marcha, esperar_hasta
from tests.backend.test_caidas import matar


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
    # La respuesta cabe en lo que el recorte del contexto le deja libre.
    assert peticion["max_tokens"] == RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA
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


async def test_si_se_cae_un_servidor_mientras_habla_el_turno_se_pierde(instalacion):
    frase = "Esta es una frase bastante larga que tarda varios segundos en decirse entera. "
    instalacion.crear_fichero("control/parakeet-server.texto", "cuéntame algo")
    instalacion.crear_fichero("control/llama-server.respuesta", frase * 4)
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await turno(instalacion, backend)
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["hablando"])

        matar(instalacion, "parakeet-server")
        await backend.esperar_estado("despertando")
        # La respuesta entera dura más de 5 s; callarse no.
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"], plazo_s=1)
        await asyncio.sleep(0.3)
        sonado = dispositivo.muestras_con_sonido
        await asyncio.sleep(1)

        assert dispositivo.muestras_con_sonido == sonado, "el asistente se ha callado"
        assert len(instalacion.registro("chat")) == 1, "y no retoma el Turno"


async def test_si_el_stt_no_contesta_a_tiempo_cuenta_como_caida(instalacion, monkeypatch):
    monkeypatch.setattr(parakeet, "PLAZO_S", 0.3)
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"])
        instalacion.controlar("parakeet-server", "cuelga")

        dispositivo.pulsar()
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["escuchando"])
        dispositivo.soltar()

        await backend.esperar_estado("despertando")


async def test_si_el_tts_no_contesta_a_tiempo_cuenta_como_caida(instalacion, monkeypatch):
    monkeypatch.setattr(qwentts, "PLAZO_S", 0.3)
    instalacion.crear_fichero("control/parakeet-server.texto", "hola")
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"])
        instalacion.controlar("tts-server", "cuelga")

        dispositivo.pulsar()
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["escuchando"])
        dispositivo.soltar()

        await backend.esperar_estado("despertando")


async def test_si_el_llm_no_contesta_a_tiempo_cuenta_como_caida(instalacion, monkeypatch):
    monkeypatch.setattr(llm, "PLAZO_S", 0.3)
    instalacion.crear_fichero("control/parakeet-server.texto", "hola")
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"])
        instalacion.controlar("llama-server", "cuelga")

        dispositivo.pulsar()
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["escuchando"])
        dispositivo.soltar()

        await backend.esperar_estado("despertando")
