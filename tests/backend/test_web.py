"""What the web client needs from the backend besides the Voice loop.

Seam 2: the running backend, seen over HTTP.
"""

from tests.backend.backend import running_backend


async def test_the_client_sends_its_ice_candidates_to_the_open_connection(installation):
    async with running_backend(installation) as backend:
        device = await backend.connect_device()

        response = await backend.http.patch(
            "/api/offer",
            json={"pc_id": device.pc_id, "candidates": [{"candidate": "", "sdp_mid": "0", "sdp_mline_index": 0}]},
        )

    assert response.status_code == 200


async def test_ice_candidates_for_an_unknown_connection_give_404(installation):
    async with running_backend(installation) as backend:
        response = await backend.http.patch("/api/offer", json={"pc_id": "nobody", "candidates": []})

    assert response.status_code == 404


async def test_it_serves_the_client_build_from_the_same_origin(installation, tmp_path):
    client = tmp_path / "dist"
    (client / "assets").mkdir(parents=True)
    (client / "index.html").write_text("<title>client</title>")
    (client / "assets" / "app.js").write_text("console.log('hola')")
    async with running_backend(installation, client=client) as backend:
        home = await backend.http.get("/")
        script = await backend.http.get("/assets/app.js")
        state = await backend.http.get("/api/state")

    assert home.text == "<title>client</title>"
    assert script.text == "console.log('hola')"
    assert state.json()["state"] == "asleep"


async def test_the_app_manifest_carries_the_product_name_and_the_source_url(installation, tmp_path):
    client = tmp_path / "dist"
    client.mkdir()
    (client / "manifest.webmanifest").write_text(
        '{"name": "", "display": "standalone",'
        ' "icons": [{"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"}]}'
    )
    async with running_backend(installation, client=client) as backend:
        response = await backend.http.get("/manifest.webmanifest")

    assert response.headers["content-type"] == "application/manifest+json"
    manifest = response.json()
    assert manifest["name"] == manifest["short_name"] == "Producto"
    assert manifest["source_url"] == "https://example.org/producto"
    assert manifest["display"] == "standalone"
    assert manifest["icons"] == [
        {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"}
    ]


async def test_the_app_asks_for_the_delegations_and_after_restarting_the_backend_the_boot_is_another(
    installation,
):
    async with running_backend(installation) as backend:
        before = (await backend.http.get("/api/delegations")).json()
    async with running_backend(installation) as backend:
        after = (await backend.http.get("/api/delegations")).json()

    assert before["delegations"] == after["delegations"] == []
    assert before["boot"] != after["boot"]
