"""`validar-config`: valida la configuración sin arrancar nada."""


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
