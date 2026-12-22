"""The protocol between the app and the backend: the custom RTVI messages.

The app sends `client-message` with a type (`t`) and some data (`d`); the backend
sends `server-message` with `{"tipo": ..., ...}`. Here are every type and the
shape of each server message. The app recognises them in
`cliente/src/asistente.ts` and `cliente/src/delegaciones.ts`: changing one here
means changing it there.
"""

from enum import StrEnum

# Client → server: types of the `client-message`s.

PRESS = "pulsar"
RELEASE = "soltar"
"""Push-to-talk: the control is pressed and released."""

HUSH = "callar"
"""The control to Hush (the bar and Esc)."""

MODE = "modo"
"""The Listening mode: `{"modo": PUSH_TO_TALK | HANDS_FREE}`."""

PUSH_TO_TALK = "push_to_talk"
HANDS_FREE = "manos_libres"


# Server → client: the `server-message`s.


class Activity(StrEnum):
    """What the awake assistant is doing, as the app sees it.

    With the models not loaded, the app sees the supervisor's state instead
    (asleep, waking or Fault).
    """

    LISTENING = "escuchando"
    THINKING = "pensando"
    SPEAKING = "hablando"
    IDLE = "reposo"


def state_message(state: str, reason: str | None = None) -> dict:
    """The assistant's state: an `Activity`, or the supervisor's state.

    `reason` explains the Fault.
    """
    message = {"tipo": "estado", "estado": state}
    if reason is not None:
        message["motivo"] = reason
    return message


def state_of_message(message: object) -> str | None:
    """The state a state `server-message` carries, or `None` if it is of another type."""
    match message:
        case {"tipo": "estado", "estado": str(state)}:
            return state
    return None


def cut_message(text: str) -> dict:
    """The assistant's interrupted Turn, as it is left.

    The app shows the sentences as they are generated; on a cut, it replaces them
    with what got said. Empty if nothing got said: the response leaves no trace.
    """
    return {"tipo": "corte", "texto": text}


def merge_message(text: str) -> dict:
    """A Turn merge, with the Turn already merged.

    The app merges the user's last Turn into the previous one and marks the merge with «+».
    """
    return {"tipo": "union", "texto": text}


def possible_interruption_message(gain: float) -> dict:
    """Asks the client to lower the voice to `gain` while deciding whether it is an Interruption."""
    return {"tipo": "posible_interrupcion", "ganancia": gain}


def restore_volume_message() -> dict:
    """Brings the assistant's voice back to its volume.

    The Interruption was false, or the assistant finished speaking while it was being decided.
    """
    return {"tipo": "recuperar_volumen"}


CREATED = "alta"
STATE_CHANGED = "estado"
ANNOUNCED = "anunciada"
"""The events of a Delegation towards the app."""


def delegation_message(event: str, delegation: dict) -> dict:
    """An event of a Delegation and how it is after it (`Delegation.to_dict`).

    `CREATED` when it is delegated; `STATE_CHANGED` when it completes, fails or is
    cancelled, with the full Result; `ANNOUNCED` when its notice leaves the inbox.
    """
    return {"tipo": "delegacion", "evento": event, "delegacion": delegation}


def other_device_message() -> dict:
    """Another device has taken the conversation: the backend closes this connection."""
    return {"tipo": "otro_dispositivo"}


def flush_playback_message() -> dict:
    """The global key hushes the voice on the client.

    Pressing in the app hushes locally before telling the server; with the key, the
    client doesn't see the gesture and has to be asked.
    """
    return {"tipo": "vaciar_reproduccion"}
