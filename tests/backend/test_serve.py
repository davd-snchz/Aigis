"""The backend as a process: `eclipse servir`, `eclipse dormir` and that it leaves no orphans."""

import asyncio
import signal
from contextlib import asynccontextmanager

import httpx

from tests.backend.backend import Device, alive, wait_until
from tests.backend.cli import launch_cli, run_cli


@asynccontextmanager
async def serve(installation):
    installation.with_free_ports()
    installation.config["delegated_agent"] = {"type": "fake"}
    config = installation.write_config()
    process = launch_cli("--config", str(config), "servir", env=installation.env)
    url = f"http://127.0.0.1:{installation.config['web']['port']}"

    async def state() -> str | None:
        try:
            async with httpx.AsyncClient(base_url=url) as client:
                return (await client.get("/api/estado")).json()["estado"]
        except httpx.TransportError:
            return None

    limit = asyncio.get_running_loop().time() + 30
    while await state() is None:
        assert process.poll() is None, "the backend exited on start"
        assert asyncio.get_running_loop().time() < limit, "the backend doesn't answer"
        await asyncio.sleep(0.1)
    try:
        yield process, url, state
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def servers_alive(installation) -> list[int]:
    return [e["pid"] for e in installation.log("start") if alive(e["pid"])]


async def wake(url, state) -> Device:
    device = await Device(url).connect()
    limit = asyncio.get_running_loop().time() + 10
    while await state() != "despierto":
        assert asyncio.get_running_loop().time() < limit
        await asyncio.sleep(0.05)
    return device


async def test_sleep_from_the_cli_unloads_the_servers_with_a_device(installation):
    async with serve(installation) as (_, url, state):
        device = await wake(url, state)
        assert len(servers_alive(installation)) == 3

        output = await asyncio.to_thread(
            run_cli, "--config", str(installation.root / "config.toml"), "dormir"
        )

        assert output.code == 0, output.text
        assert await state() == "dormido"
        assert servers_alive(installation) == []
        await device.disconnect()


async def test_if_the_backend_stops_no_servers_are_left(installation):
    async with serve(installation) as (process, url, state):
        device = await wake(url, state)

        process.send_signal(signal.SIGTERM)
        await asyncio.to_thread(process.wait, 15)
        await device.disconnect()

    assert servers_alive(installation) == []


async def test_if_the_backend_dies_no_servers_are_left(installation):
    async with serve(installation) as (process, url, state):
        device = await wake(url, state)

        process.kill()
        await asyncio.to_thread(process.wait, 15)
        await device.disconnect()

    await wait_until(lambda: servers_alive(installation) == [], timeout_s=5)
