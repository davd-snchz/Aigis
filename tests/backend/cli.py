"""Lanza el CLI del backend como un proceso aparte, como lo haría el usuario."""

import os
import subprocess
import sys
from dataclasses import dataclass


@dataclass
class Salida:
    codigo: int
    texto: str


def ejecutar_cli(*args: str, entorno: dict[str, str] | None = None) -> Salida:
    variables = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    variables.update(entorno or {})
    proceso = subprocess.run(
        [sys.executable, "-m", "aigis", *args],
        capture_output=True,
        text=True,
        env=variables,
        timeout=30,
    )
    return Salida(proceso.returncode, proceso.stdout + proceso.stderr)


def lanzar_cli(*args: str, entorno: dict[str, str] | None = None) -> subprocess.Popen:
    """Lanza el CLI sin esperar a que termine (para `servir`)."""
    variables = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    variables.update(entorno or {})
    return subprocess.Popen(
        [sys.executable, "-m", "aigis", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=variables,
    )
