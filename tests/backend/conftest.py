"""Seam 2: the backend tested as a process, through its CLI.

Each test builds a complete, valid installation in a temporary directory (dummy
binaries and models, the Persona folder and `config.toml`), breaks it at one
point and launches the real CLI in a subprocess.
"""

import contextlib
import json
import socket
import stat
import sys
from pathlib import Path

import pytest
import tomli_w

from tests.backend.cli import Output, run_cli


class Installation:
    """A directory with everything a valid configuration asks for."""

    def __init__(self, root: Path):
        self.root = root
        self.env = {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-de-prueba"}
        for name in ("llama-server", "parakeet-server", "tts-server"):
            self.create_fake_server(f"bin/{name}")
        self.create_file("models/llm.gguf")
        self.create_file("models/stt.gguf")
        self.create_file("models/tts.gguf")
        self.create_file("models/codec.gguf")
        self.create_file("persona/prompt.txt", "Eres el asistente {nombre}.")
        self.create_file("persona/referencia.wav", "RIFF")
        self.create_file("persona/referencia.txt", "Hola, ¿qué tal?")
        self.config = {
            "product_name": "Producto",
            "source_url": "https://example.org/producto",
            "persona": {"folder": "persona"},
            "llm": {
                "type": "openai",
                "url": "http://127.0.0.1:8081",
                "server": {
                    "binary": "bin/llama-server",
                    "model": "models/llm.gguf",
                    "device": "vulkan",
                },
            },
            "stt": {
                "type": "parakeet",
                "url": "http://127.0.0.1:8082",
                "server": {
                    "binary": "bin/parakeet-server",
                    "model": "models/stt.gguf",
                    "device": "cpu",
                },
            },
            "tts": {
                "type": "qwentts",
                "url": "http://127.0.0.1:8083",
                "server": {
                    "binary": "bin/tts-server",
                    "model": "models/tts.gguf",
                    "codec": "models/codec.gguf",
                    "extra_args": ["--lang", "spanish"],
                    "env": {"GGML_VK_VISIBLE_DEVICES": "0"},
                },
            },
            "vad": {"type": "silero"},
            "turn": {"type": "smart_turn"},
            "transport": {"type": "smallwebrtc"},
            "delegated_agent": {
                "type": "claude",
                "credential": "subscription",
                "max_turns": 20,
                "max_budget_usd": 1.0,
                "allowed_tools": ["Read", "Grep"],
            },
            "web": {"host": "127.0.0.1", "port": 8000},
        }

    def create_file(self, path: str, content: str = "") -> Path:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return target

    def create_binary(self, path: str) -> Path:
        target = self.create_file(path, "#!/bin/sh\nexit 0\n")
        target.chmod(target.stat().st_mode | stat.S_IXUSR)
        return target

    def create_fake_server(self, path: str) -> Path:
        """Installs `fake_server.py` as a binary; its type comes from the name."""
        source = (Path(__file__).parent / "fake_server.py").read_text()
        target = self.create_file(path, f"#!{sys.executable} -I\n{source}")
        target.chmod(target.stat().st_mode | stat.S_IXUSR)
        return target

    def with_free_ports(self) -> "Installation":
        """Puts the model servers and the web on free ports of this machine."""
        ports = [p for p in ("llm", "stt", "tts") if "url" in self.config[p]]
        free = _free_ports(len(ports) + 1)
        for port, number in zip(ports, free):
            self.config[port]["url"] = f"http://127.0.0.1:{number}"
        self.config["web"]["port"] = free[-1]
        return self

    def control(self, server: str, control: str, on: bool = True) -> None:
        """Turns a control of the fake server on or off (see `fake_server.py`)."""
        file = self.root / "control" / f"{server}.{control}"
        if on:
            self.create_file(str(file.relative_to(self.root)))
        else:
            file.unlink(missing_ok=True)

    def log(self, event: str | None = None) -> list[dict]:
        """What the fake servers have written down, in order."""
        path = self.root / "log.jsonl"
        lines = path.read_text().splitlines() if path.exists() else []
        entries = [json.loads(line) for line in lines]
        return [e for e in entries if event is None or e["event"] == event]

    def write_config(self) -> Path:
        path = self.root / "config.toml"
        path.write_bytes(tomli_w.dumps(self.config).encode())
        return path

    def validate_config(self, *args: str) -> Output:
        path = self.write_config()
        return run_cli("validate-config", "--config", str(path), *args, env=self.env)


def _free_ports(count: int) -> list[int]:
    """Free ports, all different.

    They are all reserved at once before being released: asked for one by one,
    the system can return the same one twice and two servers would clash.
    """
    with contextlib.ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(count)]
        for s in sockets:
            s.bind(("127.0.0.1", 0))
        return [s.getsockname()[1] for s in sockets]


@pytest.fixture
def installation(tmp_path: Path) -> Installation:
    return Installation(tmp_path)
