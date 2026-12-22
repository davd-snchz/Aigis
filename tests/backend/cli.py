"""Lanza el CLI del backend como un proceso aparte, como lo haría el usuario."""

import os
import subprocess
import sys
from dataclasses import dataclass


SECRETOS = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")
"""Las credenciales del Agente delegado: el proceso solo ve las que ponga el test."""


def entorno_sin_secretos() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in SECRETOS}


@dataclass
class Salida:
    codigo: int
    texto: str


def ejecutar_cli(*args: str, entorno: dict[str, str] | None = None) -> Salida:
    variables = entorno_sin_secretos()
    variables.update(entorno or {})
    proceso = subprocess.run(
        [sys.executable, "-m", "eclipse", *args],
        capture_output=True,
        text=True,
        env=variables,
        timeout=30,
    )
    return Salida(proceso.returncode, proceso.stdout + proceso.stderr)


def lanzar_cli(*args: str, entorno: dict[str, str] | None = None) -> subprocess.Popen:
    """Lanza el CLI sin esperar a que termine (para `servir`)."""
    variables = entorno_sin_secretos()
    variables.update(entorno or {})
    return subprocess.Popen(
        [sys.executable, "-m", "eclipse", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=variables,
    )
