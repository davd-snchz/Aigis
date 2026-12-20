"""La Persona llega al LLM con el nombre del producto en el hueco `{nombre}`.

El Bucle de voz (costura 1) aún no existe: hasta entonces el system prompt se
comprueba en el borde que consumirá su fábrica, la configuración cargada.
Cuando exista, este test debe mirar el system prompt que recibe el LLM falso.
"""

from aigis.configuracion import cargar


def test_el_system_prompt_lleva_el_nombre_del_producto_en_el_hueco(instalacion):
    instalacion.crear_fichero(
        "persona/prompt.txt",
        "Eres {nombre}. Si te preguntan quién eres, di que eres {nombre}.\n"
        'Nunca escribas JSON como {"clave": 1}.\n',
    )
    instalacion.config["nombre_producto"] = "Eclipse"
    for puerto in ("llm", "stt", "tts", "agente_delegado"):
        instalacion.config[puerto] = {"tipo": "falso"}

    configuracion = cargar(instalacion.escribir_config())

    assert configuracion.system_prompt == (
        "Eres Eclipse. Si te preguntan quién eres, di que eres Eclipse.\n"
        'Nunca escribas JSON como {"clave": 1}.'
    )
