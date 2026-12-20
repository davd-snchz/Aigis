"""El `config.toml` versionado en la raíz sigue el esquema.

Las rutas de los servidores apuntan a la máquina del usuario, así que se
sustituyen por las de una instalación de prueba. La Persona sí está versionada:
se valida la de verdad.
"""

import tomllib
from pathlib import Path

RAIZ = Path(__file__).parents[2]
CONFIG_VERSIONADO = RAIZ / "config.toml"


def test_el_config_versionado_es_valido_con_la_persona_versionada(instalacion):
    config = tomllib.loads(CONFIG_VERSIONADO.read_text())
    for puerto in ("llm", "stt", "tts"):
        servidor, de_prueba = config[puerto]["servidor"], instalacion.config[puerto]["servidor"]
        servidor.update({k: de_prueba[k] for k in ("binario", "modelo", "codec") if k in servidor})
    config["persona"]["carpeta"] = str(RAIZ / config["persona"]["carpeta"])
    instalacion.config = config

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_el_config_versionado_tiene_todas_las_secciones():
    config = tomllib.loads(CONFIG_VERSIONADO.read_text())

    assert {
        "llm", "stt", "tts", "vad", "turno", "transporte", "agente_delegado", "web", "persona",
    } <= config.keys()
