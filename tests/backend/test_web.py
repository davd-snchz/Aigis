"""Lo que el cliente web necesita del backend además del Bucle de voz.

Costura 2: el backend en marcha, visto por HTTP.
"""

from tests.backend.backend import backend_en_marcha


async def test_el_cliente_manda_sus_candidatos_ice_a_la_conexion_abierta(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        dispositivo = await backend.conectar_dispositivo()

        respuesta = await backend.http.patch(
            "/api/offer",
            json={"pc_id": dispositivo.pc_id, "candidates": [{"candidate": "", "sdp_mid": "0", "sdp_mline_index": 0}]},
        )

    assert respuesta.status_code == 200


async def test_candidatos_ice_de_una_conexion_desconocida_dan_404(instalacion):
    async with backend_en_marcha(instalacion) as backend:
        respuesta = await backend.http.patch("/api/offer", json={"pc_id": "nadie", "candidates": []})

    assert respuesta.status_code == 404
