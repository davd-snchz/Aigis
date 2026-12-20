"""Costura 2: el backend probado como proceso, por su CLI.

Cada test monta en un directorio temporal una instalación completa y válida
(binarios y modelos de mentira, carpeta de la Persona y `config.toml`), la
estropea en un punto y lanza el CLI de verdad en un subproceso.
"""

import stat
from pathlib import Path

import pytest
import tomli_w

from tests.backend.cli import Salida, ejecutar_cli


class Instalacion:
    """Un directorio con todo lo que pide una configuración válida."""

    def __init__(self, raiz: Path):
        self.raiz = raiz
        self.entorno = {"ANTHROPIC_API_KEY": "sk-de-prueba"}
        for nombre in ("llama-server", "parakeet-server", "tts-server"):
            self.crear_binario(f"bin/{nombre}")
        self.crear_fichero("modelos/llm.gguf")
        self.crear_fichero("modelos/stt.gguf")
        self.crear_fichero("modelos/tts.gguf")
        self.crear_fichero("modelos/codec.gguf")
        self.crear_fichero("persona/prompt.txt", "Eres el asistente {nombre}.")
        self.crear_fichero("persona/referencia.wav", "RIFF")
        self.crear_fichero("persona/referencia.txt", "Hola, ¿qué tal?")
        self.config = {
            "nombre_producto": "Producto",
            "persona": {"carpeta": "persona"},
            "llm": {
                "tipo": "openai",
                "url": "http://127.0.0.1:8081",
                "servidor": {
                    "binario": "bin/llama-server",
                    "modelo": "modelos/llm.gguf",
                    "dispositivo": "vulkan",
                },
            },
            "stt": {
                "tipo": "parakeet",
                "url": "http://127.0.0.1:8082",
                "servidor": {
                    "binario": "bin/parakeet-server",
                    "modelo": "modelos/stt.gguf",
                    "dispositivo": "cpu",
                },
            },
            "tts": {
                "tipo": "qwentts",
                "url": "http://127.0.0.1:8083",
                "servidor": {
                    "binario": "bin/tts-server",
                    "modelo": "modelos/tts.gguf",
                    "codec": "modelos/codec.gguf",
                    "args_extra": ["--lang", "spanish"],
                    "entorno": {"GGML_VK_VISIBLE_DEVICES": "0"},
                },
            },
            "vad": {"tipo": "silero"},
            "turno": {"tipo": "smart_turn"},
            "transporte": {"tipo": "smallwebrtc"},
            "agente_delegado": {
                "tipo": "claude",
                "max_turns": 20,
                "max_budget_usd": 1.0,
                "herramientas_permitidas": ["Read", "Grep"],
            },
            "web": {"host": "127.0.0.1", "puerto": 8000},
        }

    def crear_fichero(self, ruta: str, contenido: str = "") -> Path:
        destino = self.raiz / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(contenido)
        return destino

    def crear_binario(self, ruta: str) -> Path:
        destino = self.crear_fichero(ruta, "#!/bin/sh\nexit 0\n")
        destino.chmod(destino.stat().st_mode | stat.S_IXUSR)
        return destino

    def escribir_config(self) -> Path:
        ruta = self.raiz / "config.toml"
        ruta.write_bytes(tomli_w.dumps(self.config).encode())
        return ruta

    def validar_config(self, *args: str) -> Salida:
        ruta = self.escribir_config()
        return ejecutar_cli("validar-config", "--config", str(ruta), *args, entorno=self.entorno)


@pytest.fixture
def instalacion(tmp_path: Path) -> Instalacion:
    return Instalacion(tmp_path)
