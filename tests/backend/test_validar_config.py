"""`validar-config`: valida la configuración sin arrancar nada."""


def test_una_configuracion_valida_sale_con_cero(instalacion):
    salida = instalacion.validar_config()

    assert salida.codigo == 0, salida.texto
