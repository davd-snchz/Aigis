"""The versioned `config.toml` at the root follows the schema.

The servers' paths point at the user's machine, so they are replaced with those
of a test installation. The Persona is versioned: the real one is validated.
"""

import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[2]
VERSIONED_CONFIG = ROOT / "config.toml"


def test_the_versioned_config_is_valid_with_the_versioned_persona(installation):
    config = tomllib.loads(VERSIONED_CONFIG.read_text())
    for port in ("llm", "stt", "tts"):
        server, for_tests = config[port]["server"], installation.config[port]["server"]
        server.update({k: for_tests[k] for k in ("binary", "model", "codec") if k in server})
    config["persona"]["folder"] = str(ROOT / config["persona"]["folder"])
    installation.config = config

    output = installation.validate_config()

    assert output.code == 0, output.text


def test_the_versioned_config_has_every_section():
    config = tomllib.loads(VERSIONED_CONFIG.read_text())

    assert {
        "llm", "stt", "tts", "vad", "turn", "transport", "delegated_agent", "web", "persona",
    } <= config.keys()
