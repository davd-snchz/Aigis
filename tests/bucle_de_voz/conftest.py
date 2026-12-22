"""Costura 1: el Bucle de voz con adaptadores falsos.

El Bucle de voz se monta con la misma fábrica que en producción, desde un
`config.toml` de prueba con `tipo = "falso"` en el LLM, el STT, el TTS, el VAD,
el detector de turnos y el Agente delegado. Los tests actúan por el borde del
transporte y observan lo que sale: el texto que llega al TTS, los mensajes RTVI hacia el cliente y el historial.
"""

from pathlib import Path

import pytest
import tomli_w

from eclipse.configuracion import Configuracion, cargar
from tests.bucle_de_voz.costura import Costura


class ConfigDePrueba:
    """Un `config.toml` con todos los puertos falsos y su carpeta de la Persona."""

    def __init__(self, raiz: Path):
        self.raiz = raiz
        self.prompt = "Eres {nombre}, una asistente de voz."
        self.datos = {
            "nombre_producto": "Producto",
            "persona": {"carpeta": "persona"},
            "llm": {"tipo": "falso"},
            "stt": {"tipo": "falso"},
            "tts": {"tipo": "falso"},
            "vad": {"tipo": "falso"},
            "turno": {"tipo": "falso"},
            "agente_delegado": {"tipo": "falso"},
        }

    def cargar(self) -> Configuracion:
        persona = self.raiz / "persona"
        persona.mkdir(exist_ok=True)
        (persona / "prompt.txt").write_text(self.prompt)
        (persona / "referencia.wav").write_bytes(b"RIFF")
        (persona / "referencia.txt").write_text("Hola, ¿qué tal?")
        ruta = self.raiz / "config.toml"
        ruta.write_bytes(tomli_w.dumps(self.datos).encode())
        return cargar(ruta)


@pytest.fixture
def config_de_prueba(tmp_path: Path) -> ConfigDePrueba:
    return ConfigDePrueba(tmp_path)


@pytest.fixture
async def voz(config_de_prueba: ConfigDePrueba):
    """El Bucle de voz arrancado con la configuración de prueba tal cual."""
    async with Costura(config_de_prueba.cargar()) as costura:
        yield costura


@pytest.fixture
def registro():
    """Los mensajes que el backend escribe en el log (loguru), en orden."""
    from loguru import logger

    mensajes: list[str] = []
    sink = logger.add(lambda m: mensajes.append(m.record["message"]), level="INFO")
    yield mensajes
    logger.remove(sink)
