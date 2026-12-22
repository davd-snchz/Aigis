"""Supervisor de servidores de modelos: Dormido, despertando, despierto y avería.

Costura 2: el backend en marcha, con servidores de modelos falsos lanzados
como binarios desde `servidor`, visto por su API HTTP y por un dispositivo
WebRTC. El tiempo de los temporizadores lo controla el test.
"""

import asyncio
import base64

from eclipse.servidores import VOZ_PERSONA
from tests.backend.backend import backend_en_marcha, esperar_hasta, vivo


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


def contiene(argv: list[str], *trozo: str) -> bool:
    """`trozo` aparece seguido dentro de `argv`."""
    n = len(trozo)
    return any(argv[i : i + n] == list(trozo) for i in range(len(argv) - n + 1))


async def despertar_y_leer_arranques(instalacion) -> dict[str, dict]:
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
    return {e["servidor"]: e for e in instalacion.registro("arranque")}


LLAMA_FIJOS = (
    "-ngl 99 -fa on --jinja --reasoning off --reasoning-budget 0 --reasoning-format deepseek"
)


async def test_la_linea_de_comandos_lleva_los_flags_fijos_el_dispositivo_y_lo_extra(instalacion):
    instalacion.config["llm"]["servidor"].update(
        dispositivo="vulkan", args_extra=["-np", "1"], entorno={"LLAMA_X": "1"}
    )
    instalacion.config["stt"]["servidor"].update(dispositivo="cpu", args_extra=["--threads", "8"])
    instalacion.config["tts"]["servidor"].update(
        dispositivo="vulkan",
        args_extra=["--lang", "spanish"],
        entorno={"GGML_VK_VISIBLE_DEVICES": "0"},
    )

    arranques = await despertar_y_leer_arranques(instalacion)

    raiz, config = instalacion.raiz, instalacion.config
    llama = arranques["llama-server"]
    assert llama["argv"][0] == str(raiz / "bin/llama-server")
    assert contiene(llama["argv"], "-m", str(raiz / "modelos/llm.gguf"))
    assert contiene(llama["argv"], *LLAMA_FIJOS.split())
    assert contiene(llama["argv"], "-c", "8192")
    assert contiene(llama["argv"], "-dev", "Vulkan0")
    host, puerto = config["llm"]["url"].removeprefix("http://").split(":")
    assert contiene(llama["argv"], "--host", host, "--port", puerto)
    assert llama["argv"][-2:] == ["-np", "1"]
    assert llama["entorno"]["LLAMA_X"] == "1"

    parakeet = arranques["parakeet-server"]
    assert contiene(parakeet["argv"], "--model", str(raiz / "modelos/stt.gguf"))
    assert parakeet["entorno"]["PARAKEET_DEVICE"] == "cpu"
    assert parakeet["argv"][-2:] == ["--threads", "8"]

    tts = arranques["tts-server"]
    assert contiene(tts["argv"], "--model", str(raiz / "modelos/tts.gguf"))
    assert contiene(tts["argv"], "--codec", str(raiz / "modelos/codec.gguf"))
    assert tts["entorno"]["GGML_BACKEND"] == "Vulkan0"
    assert tts["entorno"]["GGML_VK_VISIBLE_DEVICES"] == "0"
    assert tts["argv"][-2:] == ["--lang", "spanish"]


async def test_llama_server_se_lanza_con_el_contexto_de_la_configuracion(instalacion):
    instalacion.config["llm"]["contexto"] = 4096

    arranques = await despertar_y_leer_arranques(instalacion)

    argv = arranques["llama-server"]["argv"]
    assert contiene(argv, "-c", "4096")
    assert "8192" not in argv


async def test_el_dispositivo_cpu_se_traduce_para_cada_servidor(instalacion):
    instalacion.config["llm"]["servidor"]["dispositivo"] = "cpu"
    instalacion.config["stt"]["servidor"]["dispositivo"] = "vulkan"
    instalacion.config["tts"]["servidor"]["dispositivo"] = "cpu"

    arranques = await despertar_y_leer_arranques(instalacion)

    assert contiene(arranques["llama-server"]["argv"], "-dev", "none")
    assert "Vulkan0" not in arranques["llama-server"]["argv"]
    assert arranques["parakeet-server"]["entorno"]["PARAKEET_DEVICE"] == "Vulkan0"
    assert arranques["tts-server"]["entorno"]["GGML_BACKEND"] == "CPU"


async def test_el_entorno_de_la_configuracion_va_encima_de_la_traduccion(instalacion):
    instalacion.config["stt"]["servidor"]["entorno"] = {"PARAKEET_DEVICE": "Vulkan1"}

    arranques = await despertar_y_leer_arranques(instalacion)

    assert arranques["parakeet-server"]["entorno"]["PARAKEET_DEVICE"] == "Vulkan1"


async def test_los_puertos_falsos_no_lanzan_nada(instalacion):
    instalacion.config["stt"] = {"tipo": "falso"}
    instalacion.config["tts"] = {"tipo": "falso"}

    arranques = await despertar_y_leer_arranques(instalacion)

    assert set(arranques) == {"llama-server"}


def pids(instalacion) -> list[int]:
    return [e["pid"] for e in instalacion.registro("arranque")]


async def test_dormir_descarga_los_servidores_aunque_haya_un_dispositivo(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")

        respuesta = await backend.http.post("/api/dormir")

        assert respuesta.status_code == 200
        assert (await backend.estado())["estado"] == "dormido"
        assert not any(vivo(pid) for pid in pids(instalacion))
        assert {e["servidor"] for e in instalacion.registro("sigterm")} == set(SERVIDORES)


def pid_de(instalacion, servidor: str) -> int:
    return next(e["pid"] for e in reversed(instalacion.registro("arranque")) if e["servidor"] == servidor)


async def test_si_sigterm_no_basta_recibe_sigkill_a_los_cinco_segundos(instalacion):
    instalacion.controlar("tts-server", "ignora-sigterm")
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        tts = pid_de(instalacion, "tts-server")

        dormir = asyncio.create_task(backend.http.post("/api/dormir"))
        await esperar_hasta(lambda: len(instalacion.registro("sigterm")) == 3)
        await esperar_hasta(backend.reloj.hay_esperas)
        backend.reloj.avanzar(4.9)
        await asyncio.sleep(0.2)
        assert vivo(tts)
        assert not dormir.done()

        backend.reloj.avanzar(0.1)
        assert (await dormir).status_code == 200
        assert not vivo(tts)


DIEZ_MINUTOS = 10 * 60


async def test_se_duerme_a_los_diez_minutos_sin_dispositivo_activo(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")

        await dispositivo.desconectar()
        await esperar_hasta(backend.reloj.hay_esperas)
        backend.reloj.avanzar(DIEZ_MINUTOS - 1)
        await asyncio.sleep(0.2)
        assert (await backend.estado())["estado"] == "despierto"

        backend.reloj.avanzar(1)
        await backend.esperar_estado("dormido")
        await esperar_hasta(lambda: not any(vivo(pid) for pid in pids(instalacion)))


async def test_con_un_dispositivo_conectado_no_se_duerme(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")

        backend.reloj.avanzar(10 * DIEZ_MINUTOS)
        await asyncio.sleep(0.2)

        assert (await backend.estado())["estado"] == "despierto"


async def test_reconectar_cancela_el_temporizador_de_dormir(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        primero = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await primero.desconectar()
        await esperar_hasta(backend.reloj.hay_esperas)
        backend.reloj.avanzar(DIEZ_MINUTOS / 2)

        await backend.conectar_dispositivo()
        await esperar_hasta(lambda: not backend.reloj.hay_esperas())
        backend.reloj.avanzar(DIEZ_MINUTOS)
        await asyncio.sleep(0.2)

        assert (await backend.estado())["estado"] == "despierto"
        assert all(vivo(pid) for pid in pids(instalacion))


async def test_si_se_conecta_durante_la_descarga_espera_y_vuelve_a_despertar(instalacion):
    instalacion.controlar("tts-server", "ignora-sigterm")
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        viejos = pids(instalacion)
        dormir = asyncio.create_task(backend.http.post("/api/dormir"))
        await esperar_hasta(lambda: len(instalacion.registro("sigterm")) == 3)
        await esperar_hasta(backend.reloj.hay_esperas)

        await backend.conectar_dispositivo()
        await asyncio.sleep(0.3)
        assert len(pids(instalacion)) == 3, "no lanza nada hasta terminar la descarga"

        backend.reloj.avanzar(5)
        await dormir
        await backend.esperar_estado("despierto")
        assert not any(vivo(pid) for pid in viejos)
        assert arrancados(instalacion) == set(SERVIDORES)
        assert len(pids(instalacion)) == 6


async def test_los_cambios_de_estado_llegan_al_cliente_por_rtvi(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()
        await backend.esperar_estado("despierto")
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["reposo"])

        await backend.http.post("/api/dormir")
        await esperar_hasta(lambda: dispositivo.estados()[-1:] == ["dormido"])

    assert dispositivo.estados() == ["dormido", "despertando", "reposo", "dormido"]


async def test_mientras_despierta_no_acepta_voz(instalacion):
    instalacion.controlar("llama-server", "cargando")
    async with backend_en_marcha(instalacion) as backend:
        await backend.conectar_dispositivo()
        await backend.esperar_estado("despertando")
        assert (await backend.estado())["acepta_voz"] is False

        instalacion.controlar("llama-server", "cargando", activo=False)
        await backend.esperar_estado("despierto")
        assert (await backend.estado())["acepta_voz"] is True
