"""El plazo de los servidores de modelos: pasado, el servidor se da por caído.

Lo comparten los adaptadores del LLM, del STT y del TTS. Agotarlo cuenta como
una caída: el adaptador avisa con `al_agotar_plazo(motivo)` y el supervisor
mata y reinicia el servidor.
"""

from collections.abc import Callable

PLAZO_S = 10
"""Tope para recibir el primer trozo de una respuesta y entre trozo y trozo (en el
STT, para la transcripción entera).

Muy por encima de lo normal: llama-server da el primer token en menos de un
segundo con el prompt en caché, Parakeet transcribe en ~50 ms en la GPU (~150 ms
en la CPU) y qwentts.cpp empieza a mandar audio en unos cientos de ms.
"""

AlAgotarPlazo = Callable[[str], None]
"""`al_agotar_plazo(motivo)`: el servidor no ha contestado a tiempo."""


def plazo_agotado(al_agotar_plazo: AlAgotarPlazo | None, servidor: str, que: str) -> str:
    """`servidor` no ha hecho `que` en el plazo: avisa (cuenta como caída) y devuelve el motivo."""
    motivo = f"{servidor} no ha {que} en {PLAZO_S:g} s"
    if al_agotar_plazo:
        al_agotar_plazo(motivo)
    return motivo
