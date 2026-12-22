"""Tecla global de push-to-talk: funciona aunque la app no tenga el foco.

El contrato son los endpoints locales `/api/pulsar` y `/api/soltar` del backend:
actúan sobre el Dispositivo activo y, sin él, no hacen nada. Los llaman el CLI
(`ptt press|release`, para los binds nativos de sway, otros wlroots y X11) y el
demonio del portal XDG GlobalShortcuts (Hyprland, KDE, GNOME).

Si el backend no está, la tecla no hace nada: el fallo solo queda en el log.
"""

import httpx
from loguru import logger

from eclipse.configuracion import Web

PLAZO_S = 2
"""Una tecla que tarda más que esto en responder ya no sirve para hablar."""


def url_del_backend(web: Web) -> str:
    return f"http://{web.host}:{web.puerto}"


def pulsar(url: str) -> bool:
    return _llamar(url, "pulsar")


def soltar(url: str) -> bool:
    return _llamar(url, "soltar")


def _llamar(url: str, accion: str) -> bool:
    """Devuelve si el backend ha contestado; el fallo solo va al log."""
    try:
        respuesta = httpx.post(f"{url}/api/{accion}", timeout=PLAZO_S)
        respuesta.raise_for_status()
    except httpx.HTTPError as error:
        logger.error(f"No se pudo {accion} en el backend ({url}): {error!r}")
        return False
    if not respuesta.json().get("dispositivo_activo"):
        logger.info(f"Tecla de push-to-talk sin Dispositivo activo: {accion} no hace nada")
    return True
