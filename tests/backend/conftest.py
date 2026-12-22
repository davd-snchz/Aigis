"""Costura 2: el backend probado como proceso, por su CLI.

Cada test monta en un directorio temporal una instalación completa y válida
(binarios y modelos de mentira, carpeta de la Persona y `config.toml`), la
estropea en un punto y lanza el CLI de verdad en un subproceso.
"""

import contextlib
import json
import socket
import stat
import sys
from pathlib import Path

import pytest
import tomli_w

from tests.backend.cli import Salida, ejecutar_cli


class Instalacion:
    """Un directorio con todo lo que pide una configuración válida."""

    def __init__(self, raiz: Path):
        self.raiz = raiz
        self.entorno = {"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-de-prueba"}
        for nombre in ("llama-server", "parakeet-server", "tts-server"):
            self.crear_servidor_falso(f"bin/{nombre}")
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
                "credencial": "suscripcion",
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

    def crear_servidor_falso(self, ruta: str) -> Path:
        """Instala `servidor_falso.py` como binario; su tipo sale del nombre."""
        fuente = (Path(__file__).parent / "servidor_falso.py").read_text()
        destino = self.crear_fichero(ruta, f"#!{sys.executable} -I\n{fuente}")
        destino.chmod(destino.stat().st_mode | stat.S_IXUSR)
        return destino

    def con_puertos_libres(self) -> "Instalacion":
        """Pone los servidores de modelos y la web en puertos libres de esta máquina."""
        puertos = [p for p in ("llm", "stt", "tts") if "url" in self.config[p]]
        libres = _puertos_libres(len(puertos) + 1)
        for puerto, libre in zip(puertos, libres):
            self.config[puerto]["url"] = f"http://127.0.0.1:{libre}"
        self.config["web"]["puerto"] = libres[-1]
        return self

    def controlar(self, servidor: str, control: str, activo: bool = True) -> None:
        """Activa o quita un control del servidor falso (ver `servidor_falso.py`)."""
        fichero = self.raiz / "control" / f"{servidor}.{control}"
        if activo:
            self.crear_fichero(str(fichero.relative_to(self.raiz)))
        else:
            fichero.unlink(missing_ok=True)

    def registro(self, evento: str | None = None) -> list[dict]:
        """Lo que han apuntado los servidores falsos, en orden."""
        ruta = self.raiz / "registro.jsonl"
        lineas = ruta.read_text().splitlines() if ruta.exists() else []
        entradas = [json.loads(linea) for linea in lineas]
        return [e for e in entradas if evento is None or e["evento"] == evento]

    def escribir_config(self) -> Path:
        ruta = self.raiz / "config.toml"
        ruta.write_bytes(tomli_w.dumps(self.config).encode())
        return ruta

    def validar_config(self, *args: str) -> Salida:
        ruta = self.escribir_config()
        return ejecutar_cli("validar-config", "--config", str(ruta), *args, entorno=self.entorno)


def _puertos_libres(cuantos: int) -> list[int]:
    """Puertos libres y distintos entre sí.

    Se reservan todos a la vez antes de soltarlos: pedidos de uno en uno, el
    sistema puede devolver dos veces el mismo y dos servidores chocarían.
    """
    with contextlib.ExitStack() as pila:
        sockets = [pila.enter_context(socket.socket()) for _ in range(cuantos)]
        for s in sockets:
            s.bind(("127.0.0.1", 0))
        return [s.getsockname()[1] for s in sockets]


@pytest.fixture
def instalacion(tmp_path: Path) -> Instalacion:
    return Instalacion(tmp_path)
