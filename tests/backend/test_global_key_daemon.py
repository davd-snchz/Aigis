"""The global key daemon: registers the key with the XDG GlobalShortcuts portal.

Seam 2: the running backend, a connected device, a fake portal on a private
session bus and the daemon as a process (`eclipse tecla-global`).
"""

import asyncio
import signal
import subprocess
import sys

from tests.backend.backend import running_backend, wait_until
from tests.backend.cli import env_without_secrets
from tests.backend.fake_portal import FakePortal, private_bus
from tests.backend.test_global_key import idle


def launch_daemon(installation, address: str) -> subprocess.Popen:
    env = env_without_secrets()
    env["DBUS_SESSION_BUS_ADDRESS"] = address
    return subprocess.Popen(
        [sys.executable, "-m", "eclipse", "--config", str(installation.root / "config.toml"), "tecla-global"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )


async def test_the_portal_key_makes_a_turn_on_the_active_device(installation):
    installation.create_file("control/llama-server.response", "Hola.")
    async with private_bus() as address, running_backend(installation) as backend:
        portal = await FakePortal(address).start()
        pc = await idle(backend)
        installation.create_file("control/parakeet-server.text", "qué hora es")
        daemon = launch_daemon(installation, address)
        try:
            await wait_until(lambda: portal.shortcuts or daemon.poll() is not None)
            [(shortcut, options)] = portal.shortcuts

            await portal.activate(shortcut)
            await wait_until(lambda: pc.states()[-1:] == ["escuchando"])
            await portal.deactivate(shortcut)
            await wait_until(lambda: len(installation.log("chat")) == 1)

            daemon.send_signal(signal.SIGTERM)
            code = await asyncio.to_thread(daemon.wait, 5)
        finally:
            if daemon.poll() is None:
                daemon.kill()
            output = daemon.stdout.read()
            await portal.close()

    assert code == 0, output
    assert options["description"]
    assert portal.app_id
