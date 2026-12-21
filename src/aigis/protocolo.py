"""El protocolo entre la app y el backend: los mensajes RTVI propios.

La app manda `client-message` con un tipo (`t`) y unos datos (`d`); el backend
manda `server-message` con `{"tipo": ..., ...}`. Aquí están todos los tipos y la
forma de cada mensaje del servidor. La app los reconoce en
`cliente/src/asistente.ts` y `cliente/src/delegaciones.ts`: cambiar uno aquí
obliga a cambiarlo allí.
"""

from enum import StrEnum

# Cliente → servidor: tipos de los `client-message`.

PULSAR = "pulsar"
SOLTAR = "soltar"
"""Push-to-talk: el control se pulsa y se suelta."""

CALLAR = "callar"
"""El control para callar (la barra y Esc)."""

MODO = "modo"
"""El Modo de escucha: `{"modo": PUSH_TO_TALK | MANOS_LIBRES}`."""

PUSH_TO_TALK = "push_to_talk"
MANOS_LIBRES = "manos_libres"


# Servidor → cliente: los `server-message`.


class Actividad(StrEnum):
    """Qué hace el asistente despierto, tal como lo ve la app.

    Con los modelos sin cargar, la app ve en su lugar el estado del supervisor
    (dormido, despertando o avería).
    """

    ESCUCHANDO = "escuchando"
    PENSANDO = "pensando"
    HABLANDO = "hablando"
    REPOSO = "reposo"


def mensaje_de_estado(estado: str, motivo: str | None = None) -> dict:
    """El estado del asistente: una `Actividad`, o el estado del supervisor.

    `motivo` explica la avería.
    """
    mensaje = {"tipo": "estado", "estado": estado}
    if motivo is not None:
        mensaje["motivo"] = motivo
    return mensaje


def estado_del_mensaje(mensaje: object) -> str | None:
    """El estado que lleva un `server-message` de estado, o `None` si es de otro tipo."""
    match mensaje:
        case {"tipo": "estado", "estado": str(estado)}:
            return estado
    return None


def mensaje_de_corte(texto: str) -> dict:
    """El Turno del asistente interrumpido, tal como queda.

    La app muestra las frases según se generan; al cortar, las sustituye por lo
    que llegó a decirse. Vacío si no llegó a decir nada: la respuesta no deja rastro.
    """
    return {"tipo": "corte", "texto": texto}


def mensaje_de_union(texto: str) -> dict:
    """Una Unión de Turnos, con el Turno ya unido.

    La app funde el último Turno del usuario con el anterior y marca la unión con «+».
    """
    return {"tipo": "union", "texto": texto}


def mensaje_de_posible_interrupcion(ganancia: float) -> dict:
    """Pide al cliente bajar la voz a `ganancia` mientras se decide si es una Interrupción."""
    return {"tipo": "posible_interrupcion", "ganancia": ganancia}


def mensaje_de_recuperar_volumen() -> dict:
    """Devuelve la voz del asistente a su volumen.

    La Interrupción era falsa, o el asistente ha acabado de hablar mientras se decidía.
    """
    return {"tipo": "recuperar_volumen"}


ALTA = "alta"
CAMBIO_DE_ESTADO = "estado"
ANUNCIADA = "anunciada"
"""Los eventos de una Delegación hacia la app."""


def mensaje_de_delegacion(evento: str, delegacion: dict) -> dict:
    """Un evento de una Delegación y cómo queda tras él (`Delegacion.a_dict`).

    `alta` al encargarla; `estado` al terminar, fallar o cancelarse, con el
    Resultado completo; `anunciada` cuando su aviso sale de la bandeja.
    """
    return {"tipo": "delegacion", "evento": evento, "delegacion": delegacion}


def mensaje_de_otro_dispositivo() -> dict:
    """Otro dispositivo ha tomado la conversación: el backend cierra esta conexión."""
    return {"tipo": "otro_dispositivo"}


def mensaje_de_vaciar_reproduccion() -> dict:
    """La tecla global calla la voz en el cliente.

    Pulsar en la app calla en local antes de avisar al servidor; con la tecla, el
    cliente no se entera del gesto y hay que pedírselo.
    """
    return {"tipo": "vaciar_reproduccion"}
