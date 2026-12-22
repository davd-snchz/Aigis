"""The push-to-talk global key: it works even if the app doesn't have the focus.

The contract is the backend's local endpoints `/api/pulsar` and `/api/soltar`:
they act on the Active device and, without one, do nothing. They are called by
the CLI (`ptt press|release`, for the native binds of sway, other wlroots and
X11) and by the XDG GlobalShortcuts portal daemon (Hyprland, KDE, GNOME).

If the backend isn't there, the key does nothing: the failure only goes to the log.
"""

import httpx
from loguru import logger

from eclipse.config import Web

TIMEOUT_S = 2
"""A key that takes longer than this to answer is no use for talking."""


def backend_url(web: Web) -> str:
    return f"http://{web.host}:{web.port}"


def press(url: str) -> bool:
    return _call(url, "pulsar")


def release(url: str) -> bool:
    return _call(url, "soltar")


def _call(url: str, action: str) -> bool:
    """Returns whether the backend answered; the failure only goes to the log."""
    try:
        response = httpx.post(f"{url}/api/{action}", timeout=TIMEOUT_S)
        response.raise_for_status()
    except httpx.HTTPError as error:
        logger.error(f"No se pudo llamar a /api/{action} en el backend ({url}): {error!r}")
        return False
    if not response.json().get("dispositivo_activo"):
        logger.info(f"Tecla de push-to-talk sin Dispositivo activo: /api/{action} no hace nada")
    return True
