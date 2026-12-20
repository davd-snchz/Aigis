"""El `config.toml` versionado en la raíz sigue el esquema.

Sus rutas apuntan a la máquina del usuario, así que se sustituyen por las de
una instalación de prueba; todo lo demás se valida tal cual.
"""

import tomllib
from pathlib import Path

CONFIG_VERSIONADO = Path(__file__).parents[2] / "config.toml"


def test_el_config_versionado_es_valido_con_rutas_que_existen(instalacion):
    config = tomllib.loads(CONFIG_VERSIONADO.read_text())
    for puerto in ("llm", "stt", "tts"):
        config[puerto]["servidor"].update(
            {k: instalacion.config[puerto]["servidor"][k] for k in ("binario", "modelo")}
        )
    config["persona"] = instalacion.config["persona"]
    instalacion.config = config

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_el_config_versionado_tiene_todas_las_secciones():
    config = tomllib.loads(CONFIG_VERSIONADO.read_text())

    assert {
        "llm", "stt", "tts", "vad", "turno", "transporte", "agente_delegado", "web", "persona",
    } <= config.keys()
