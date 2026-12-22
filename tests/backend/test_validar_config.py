"""`validar-config`: valida la configuración sin arrancar nada."""

from tests.backend.cli import ejecutar_cli


def test_una_configuracion_valida_sale_con_cero(instalacion):
    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_una_errata_en_una_clave_se_rechaza_y_se_nombra(instalacion):
    instalacion.config["tts"]["servidor"]["args_extras"] = ["--lang", "spanish"]

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " tts.servidor.args_extras:" in salida.texto


def test_una_seccion_desconocida_se_rechaza(instalacion):
    instalacion.config["agente"] = {"tipo": "claude"}

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert "agente" in salida.texto


def test_un_tipo_desconocido_se_rechaza_y_se_listan_los_validos(instalacion):
    instalacion.config["llm"]["tipo"] = "ollama"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert "llm" in salida.texto
    assert "ollama" in salida.texto
    assert "'openai'" in salida.texto and "'falso'" in salida.texto


def test_el_tipo_falso_no_pide_servidor(instalacion):
    for puerto in ("llm", "stt", "tts", "agente_delegado"):
        instalacion.config[puerto] = {"tipo": "falso"}

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_un_binario_que_falta_se_rechaza_con_su_ruta(instalacion):
    instalacion.config["llm"]["servidor"]["binario"] = "bin/no-existe"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " llm.servidor.binario:" in salida.texto
    assert str(instalacion.raiz / "bin/no-existe") in salida.texto


def test_un_binario_sin_permiso_de_ejecucion_se_rechaza(instalacion):
    instalacion.crear_fichero("bin/no-ejecutable", "#!/bin/sh\n")
    instalacion.config["stt"]["servidor"]["binario"] = "bin/no-ejecutable"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " stt.servidor.binario:" in salida.texto


def test_un_modelo_que_falta_se_rechaza_con_su_ruta(instalacion):
    instalacion.config["tts"]["servidor"]["modelo"] = "modelos/qwen-tts-1.7B"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " tts.servidor.modelo:" in salida.texto
    assert str(instalacion.raiz / "modelos/qwen-tts-1.7B") in salida.texto


def test_las_rutas_son_relativas_al_fichero_de_configuracion_y_admiten_virgulilla(instalacion):
    casa = instalacion.raiz / "casa"
    instalacion.crear_binario("casa/llama.cpp/llama-server")
    instalacion.entorno["HOME"] = str(casa)
    instalacion.config["llm"]["servidor"]["binario"] = "~/llama.cpp/llama-server"

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_los_ficheros_de_la_persona_que_faltan_se_nombran_todos(instalacion):
    (instalacion.raiz / "persona/referencia.wav").unlink()
    (instalacion.raiz / "persona/referencia.txt").unlink()

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " persona.carpeta:" in salida.texto
    assert "referencia.wav" in salida.texto
    assert "referencia.txt" in salida.texto
    assert "prompt.txt" not in salida.texto


def test_una_carpeta_de_persona_que_no_existe_se_rechaza(instalacion):
    instalacion.config["persona"]["carpeta"] = "otra-persona"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " persona.carpeta:" in salida.texto
    assert str(instalacion.raiz / "otra-persona") in salida.texto


def test_un_prompt_sin_el_hueco_del_nombre_se_rechaza(instalacion):
    instalacion.crear_fichero("persona/prompt.txt", "Eres Eclipse, una asistente.")

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " persona.carpeta:" in salida.texto
    assert "{nombre}" in salida.texto


def test_el_agente_claude_con_la_suscripcion_sin_token_se_rechaza(instalacion):
    del instalacion.entorno["CLAUDE_CODE_OAUTH_TOKEN"]
    instalacion.entorno["ANTHROPIC_API_KEY"] = "sk-de-prueba"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " agente_delegado:" in salida.texto
    assert "CLAUDE_CODE_OAUTH_TOKEN" in salida.texto


def test_el_agente_claude_con_api_key_sin_api_key_se_rechaza(instalacion):
    instalacion.config["agente_delegado"]["credencial"] = "api_key"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " agente_delegado:" in salida.texto
    assert "ANTHROPIC_API_KEY" in salida.texto


def test_el_agente_claude_con_api_key_no_pide_el_token(instalacion):
    instalacion.config["agente_delegado"]["credencial"] = "api_key"
    instalacion.entorno = {"ANTHROPIC_API_KEY": "sk-de-prueba"}

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_el_agente_claude_sin_credencial_se_rechaza(instalacion):
    del instalacion.config["agente_delegado"]["credencial"]

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " agente_delegado.credencial:" in salida.texto


def test_el_agente_falso_no_pide_credenciales(instalacion):
    instalacion.entorno = {}
    instalacion.config["agente_delegado"] = {"tipo": "falso"}

    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto


def test_todos_los_errores_salen_juntos(instalacion):
    instalacion.config["llm"]["tipo"] = "ollama"
    instalacion.config["stt"]["servidor"]["modelo"] = "modelos/no-existe.gguf"
    instalacion.config["tts"]["servidor"]["dispositivo"] = "rocm"
    instalacion.config["web"]["puerto_web"] = 8000
    (instalacion.raiz / "persona/referencia.txt").unlink()
    del instalacion.entorno["CLAUDE_CODE_OAUTH_TOKEN"]

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    for clave in (
        " llm:",
        " stt.servidor.modelo:",
        " tts.servidor.dispositivo:",
        " web.puerto_web:",
        " persona.carpeta:",
        " agente_delegado:",
    ):
        assert clave in salida.texto


def test_un_fichero_de_configuracion_que_no_existe_se_rechaza(tmp_path):

    salida = ejecutar_cli("validar-config", "--config", str(tmp_path / "no-existe.toml"))

    assert salida.codigo != 0
    assert "no-existe.toml" in salida.texto


def test_un_toml_mal_formado_se_rechaza(instalacion):
    ruta = instalacion.crear_fichero("roto.toml", "[llm\ntipo = 'falso'\n")

    salida = ejecutar_cli("validar-config", "--config", str(ruta))

    assert salida.codigo != 0
    assert "roto.toml" in salida.texto


def test_el_tts_qwentts_pide_el_codec(instalacion):
    del instalacion.config["tts"]["servidor"]["codec"]

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " tts.servidor.codec:" in salida.texto


def test_un_codec_que_falta_se_rechaza_con_su_ruta(instalacion):
    instalacion.config["tts"]["servidor"]["codec"] = "modelos/no-existe.gguf"

    salida = instalacion.validar_config()

    assert salida.codigo != 0
    assert " tts.servidor.codec:" in salida.texto
    assert str(instalacion.raiz / "modelos/no-existe.gguf") in salida.texto
