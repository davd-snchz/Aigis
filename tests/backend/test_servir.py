"""El backend como proceso: `eclipse servir`, `eclipse dormir` y que no deje huérfanos."""

import asyncio
import signal
from contextlib import asynccontextmanager

import httpx

from tests.backend.backend import Dispositivo, esperar_hasta, vivo
from tests.backend.cli import ejecutar_cli, lanzar_cli


@asynccontextmanager
async def servir(instalacion):
    instalacion.con_puertos_libres()
    instalacion.config["agente_delegado"] = {"tipo": "falso"}
    config = instalacion.escribir_config()
    proceso = lanzar_cli("--config", str(config), "servir", entorno=instalacion.entorno)
    url = f"http://127.0.0.1:{instalacion.config['web']['puerto']}"

    async def estado() -> str | None:
        try:
            async with httpx.AsyncClient(base_url=url) as cliente:
                return (await cliente.get("/api/estado")).json()["estado"]
        except httpx.TransportError:
            return None

    limite = asyncio.get_running_loop().time() + 30
    while await estado() is None:
        assert proceso.poll() is None, "el backend terminó al arrancar"
        assert asyncio.get_running_loop().time() < limite, "el backend no responde"
        await asyncio.sleep(0.1)
    try:
        yield proceso, url, estado
    finally:
        if proceso.poll() is None:
            proceso.kill()
            proceso.wait()


def servidores_vivos(instalacion) -> list[int]:
    return [e["pid"] for e in instalacion.registro("arranque") if vivo(e["pid"])]


async def despertar(url, estado) -> Dispositivo:
    dispositivo = await Dispositivo(url).conectar()
    limite = asyncio.get_running_loop().time() + 10
    while await estado() != "despierto":
        assert asyncio.get_running_loop().time() < limite
        await asyncio.sleep(0.05)
    return dispositivo


async def test_dormir_desde_el_cli_descarga_los_servidores_con_un_dispositivo(instalacion):
    async with servir(instalacion) as (_, url, estado):
        dispositivo = await despertar(url, estado)
        assert len(servidores_vivos(instalacion)) == 3

        salida = await asyncio.to_thread(
            ejecutar_cli, "--config", str(instalacion.raiz / "config.toml"), "dormir"
        )

        assert salida.codigo == 0, salida.texto
        assert await estado() == "dormido"
        assert servidores_vivos(instalacion) == []
        await dispositivo.desconectar()


async def test_si_el_backend_se_para_no_quedan_servidores(instalacion):
    async with servir(instalacion) as (proceso, url, estado):
        dispositivo = await despertar(url, estado)

        proceso.send_signal(signal.SIGTERM)
        await asyncio.to_thread(proceso.wait, 15)
        await dispositivo.desconectar()

    assert servidores_vivos(instalacion) == []


async def test_si_el_backend_muere_no_quedan_servidores(instalacion):
    async with servir(instalacion) as (proceso, url, estado):
        dispositivo = await despertar(url, estado)

        proceso.kill()
        await asyncio.to_thread(proceso.wait, 15)
        await dispositivo.desconectar()

    await esperar_hasta(lambda: servidores_vivos(instalacion) == [], plazo_s=5)
