"""Seam 1: the Voice loop with fake adapters.

The Voice loop is built with the same factory as in production, from a test
`config.toml` with `type = "fake"` in the LLM, the STT, the TTS, the VAD, the
turn analyzer and the Delegated agent. The tests act at the transport's edge
and observe what comes out: the text reaching the TTS, the RTVI messages to the
client and the history.
"""

from pathlib import Path

import pytest
import tomli_w

from eclipse.config import Config, load
from tests.voice_loop.seam import Seam


class ConfigForTests:
    """A `config.toml` with every port fake, and its Persona folder."""

    def __init__(self, root: Path):
        self.root = root
        self.prompt = "Eres {nombre}, una asistente de voz."
        self.data = {
            "product_name": "Producto",
            "source_url": "https://example.org/producto",
            "persona": {"folder": "persona"},
            "llm": {"type": "fake"},
            "stt": {"type": "fake"},
            "tts": {"type": "fake"},
            "vad": {"type": "fake"},
            "turn": {"type": "fake"},
            "delegated_agent": {"type": "fake"},
        }

    def load(self) -> Config:
        persona = self.root / "persona"
        persona.mkdir(exist_ok=True)
        (persona / "prompt.txt").write_text(self.prompt)
        (persona / "referencia.wav").write_bytes(b"RIFF")
        (persona / "referencia.txt").write_text("Hola, ¿qué tal?")
        path = self.root / "config.toml"
        path.write_bytes(tomli_w.dumps(self.data).encode())
        return load(path)


@pytest.fixture
def test_config(tmp_path: Path) -> ConfigForTests:
    return ConfigForTests(tmp_path)


@pytest.fixture
async def voice(test_config: ConfigForTests):
    """The Voice loop started with the test configuration as is."""
    async with Seam(test_config.load()) as seam:
        yield seam


@pytest.fixture
def log():
    """The messages the backend writes to the log (loguru), in order."""
    from loguru import logger

    messages: list[str] = []
    sink = logger.add(lambda m: messages.append(m.record["message"]), level="INFO")
    yield messages
    logger.remove(sink)
