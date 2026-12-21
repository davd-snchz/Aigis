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


async def test_sirve_el_build_del_cliente_en_el_mismo_origen(instalacion, tmp_path):
    cliente = tmp_path / "dist"
    (cliente / "assets").mkdir(parents=True)
    (cliente / "index.html").write_text("<title>cliente</title>")
    (cliente / "assets" / "app.js").write_text("console.log('hola')")
    async with backend_en_marcha(instalacion, cliente=cliente) as backend:
        portada = await backend.http.get("/")
        script = await backend.http.get("/assets/app.js")
        estado = await backend.http.get("/api/estado")

    assert portada.text == "<title>cliente</title>"
    assert script.text == "console.log('hola')"
    assert estado.json()["estado"] == "dormido"


async def test_el_manifest_de_la_app_lleva_el_nombre_del_producto(instalacion, tmp_path):
    cliente = tmp_path / "dist"
    cliente.mkdir()
    (cliente / "manifest.webmanifest").write_text(
        '{"name": "", "display": "standalone",'
        ' "icons": [{"src": "/iconos/icono-512.png", "sizes": "512x512", "type": "image/png"}]}'
    )
    async with backend_en_marcha(instalacion, cliente=cliente) as backend:
        respuesta = await backend.http.get("/manifest.webmanifest")

    assert respuesta.headers["content-type"] == "application/manifest+json"
    manifest = respuesta.json()
    assert manifest["name"] == manifest["short_name"] == "Producto"
    assert manifest["display"] == "standalone"
    assert manifest["icons"] == [
        {"src": "/iconos/icono-512.png", "sizes": "512x512", "type": "image/png"}
    ]


async def test_la_app_pide_las_delegaciones_y_tras_reiniciar_el_backend_el_arranque_es_otro(
    instalacion,
):
    async with backend_en_marcha(instalacion) as backend:
        antes = (await backend.http.get("/api/delegaciones")).json()
    async with backend_en_marcha(instalacion) as backend:
        despues = (await backend.http.get("/api/delegaciones")).json()

    assert antes["delegaciones"] == despues["delegaciones"] == []
    assert antes["arranque"] != despues["arranque"]
