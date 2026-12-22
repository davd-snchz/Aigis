"""Launches the backend's CLI as a separate process, as the user would."""

import os
import subprocess
import sys
from dataclasses import dataclass


SECRETS = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")
"""The Delegated agent's credentials: the process only sees those the test sets."""


def env_without_secrets() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in SECRETS}


@dataclass
class Output:
    code: int
    text: str


def run_cli(*args: str, env: dict[str, str] | None = None) -> Output:
    variables = env_without_secrets()
    variables.update(env or {})
    process = subprocess.run(
        [sys.executable, "-m", "eclipse", *args],
        capture_output=True,
        text=True,
        env=variables,
        timeout=30,
    )
    return Output(process.returncode, process.stdout + process.stderr)


def launch_cli(*args: str, env: dict[str, str] | None = None) -> subprocess.Popen:
    """Launches the CLI without waiting for it to finish (for `servir`)."""
    variables = env_without_secrets()
    variables.update(env or {})
    return subprocess.Popen(
        [sys.executable, "-m", "eclipse", *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=variables,
    )
