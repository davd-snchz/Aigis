"""`validar-config`: valida la configuración sin arrancar nada."""

from tests.backend.cli import ejecutar_cli


def test_una_configuracion_valida_sale_con_cero(instalacion):
    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_una_errata_en_una_clave_se_rechaza_y_se_nombra(instalacion):
    instalacion.config["tts"]["server"]["extra_arg"] = ["--lang", "spanish"]

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " tts.server.extra_arg:" in salida.texto


def test_una_seccion_desconocida_se_rechaza(instalacion):
    instalacion.config["agent"] = {"type": "claude"}

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert "agent" in salida.texto


def test_un_tipo_desconocido_se_rechaza_y_se_listan_los_validos(instalacion):
    instalacion.config["llm"]["type"] = "ollama"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert "llm" in salida.texto
    assert "ollama" in salida.texto
    assert "'openai'" in salida.texto and "'fake'" in salida.texto


def test_el_tipo_falso_no_pide_servidor(instalacion):
    for puerto in ("llm", "stt", "tts", "delegated_agent"):
        instalacion.config[puerto] = {"type": "fake"}

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_un_binario_que_falta_se_rechaza_con_su_ruta(instalacion):
    instalacion.config["llm"]["server"]["binary"] = "bin/no-existe"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " llm.server.binary:" in salida.texto
    assert str(instalacion.raiz / "bin/no-existe") in salida.texto


def test_un_binario_sin_permiso_de_ejecucion_se_rechaza(instalacion):
    instalacion.crear_fichero("bin/no-ejecutable", "#!/bin/sh\n")
    instalacion.config["stt"]["server"]["binary"] = "bin/no-ejecutable"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " stt.server.binary:" in salida.texto


def test_un_modelo_que_falta_se_rechaza_con_su_ruta(instalacion):
    instalacion.config["tts"]["server"]["model"] = "modelos/qwen-tts-1.7B"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " tts.server.model:" in salida.texto
    assert str(instalacion.raiz / "modelos/qwen-tts-1.7B") in salida.texto


def test_las_rutas_son_relativas_al_fichero_de_configuracion_y_admiten_virgulilla(instalacion):
    casa = instalacion.raiz / "casa"
    instalacion.crear_binario("casa/llama.cpp/llama-server")
    instalacion.entorno["HOME"] = str(casa)
    instalacion.config["llm"]["server"]["binary"] = "~/llama.cpp/llama-server"

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_los_ficheros_de_la_persona_que_faltan_se_nombran_todos(instalacion):
    (instalacion.raiz / "persona/referencia.wav").unlink()
    (instalacion.raiz / "persona/referencia.txt").unlink()

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " persona.folder:" in salida.texto
    assert "referencia.wav" in salida.texto
    assert "referencia.txt" in salida.texto
    assert "prompt.txt" not in salida.texto


def test_una_carpeta_de_persona_que_no_existe_se_rechaza(instalacion):
    instalacion.config["persona"]["folder"] = "otra-persona"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " persona.folder:" in salida.texto
    assert str(instalacion.raiz / "otra-persona") in salida.texto


def test_un_prompt_sin_el_hueco_del_nombre_se_rechaza(instalacion):
    instalacion.crear_fichero("persona/prompt.txt", "Eres Eclipse, una asistente.")

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " persona.folder:" in salida.texto
    assert "{nombre}" in salida.texto


def test_el_agente_claude_con_la_suscripcion_sin_token_se_rechaza(instalacion):
    del instalacion.entorno["CLAUDE_CODE_OAUTH_TOKEN"]
    instalacion.entorno["ANTHROPIC_API_KEY"] = "sk-de-prueba"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " delegated_agent:" in salida.texto
    assert "CLAUDE_CODE_OAUTH_TOKEN" in salida.texto


def test_el_agente_claude_con_api_key_sin_api_key_se_rechaza(instalacion):
    instalacion.config["delegated_agent"]["credential"] = "api_key"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " delegated_agent:" in salida.texto
    assert "ANTHROPIC_API_KEY" in salida.texto


def test_el_agente_claude_con_api_key_no_pide_el_token(instalacion):
    instalacion.config["delegated_agent"]["credential"] = "api_key"
    instalacion.entorno = {"ANTHROPIC_API_KEY": "sk-de-prueba"}

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_el_agente_claude_sin_credencial_se_rechaza(instalacion):
    del instalacion.config["delegated_agent"]["credential"]

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " delegated_agent.credential:" in salida.texto


def test_el_agente_falso_no_pide_credenciales(instalacion):
    instalacion.entorno = {}
    instalacion.config["delegated_agent"] = {"type": "fake"}

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_todos_los_errores_salen_juntos(instalacion):
    instalacion.config["llm"]["type"] = "ollama"
    instalacion.config["stt"]["server"]["model"] = "modelos/no-existe.gguf"
    instalacion.config["tts"]["server"]["device"] = "rocm"
    instalacion.config["web"]["web_port"] = 8000
    (instalacion.raiz / "persona/referencia.txt").unlink()
    del instalacion.entorno["CLAUDE_CODE_OAUTH_TOKEN"]

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    for clave in (
        " llm:",
        " stt.server.model:",
        " tts.server.device:",
        " web.web_port:",
        " persona.folder:",
        " delegated_agent:",
    ):
        assert clave in salida.texto


def test_un_fichero_de_configuracion_que_no_existe_se_rechaza(tmp_path):

    salida = ejecutar_cli("validar-config", "--config", str(tmp_path / "no-existe.toml"))

    assert salida.codigo != 0
    assert "no-existe.toml" in salida.texto


def test_un_toml_mal_formado_se_rechaza(instalacion):
    ruta = instalacion.crear_fichero("roto.toml", "[llm\ntype = 'fake'\n")

    salida = ejecutar_cli("validar-config", "--config", str(ruta))

    assert salida.codigo != 0
    assert "roto.toml" in salida.texto


def test_el_tts_qwentts_pide_el_codec(instalacion):
    del instalacion.config["tts"]["server"]["codec"]

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " tts.server.codec:" in salida.texto


def test_un_codec_que_falta_se_rechaza_con_su_ruta(instalacion):
    instalacion.config["tts"]["server"]["codec"] = "modelos/no-existe.gguf"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " tts.server.codec:" in salida.texto
    assert str(instalacion.raiz / "modelos/no-existe.gguf") in salida.texto
