"""Configuración del backend: un único `config.toml`, validado al arrancar.

Cada puerto es una sección con un `tipo` contra un registro cerrado (una unión
discriminada): cambiar de pieza es cambiar ese valor. Los thresholds del dominio
no son configuración; viven en `eclipse.thresholds`.
"""

import os
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Annotated, ClassVar, Literal

from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    ValidationError,
    ValidationInfo,
    model_validator,
)
from pydantic_core import PydanticCustomError

from eclipse.thresholds import RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA

RUTA_POR_DEFECTO = Path("config.toml")


class ConfiguracionInvalida(Exception):
    """La configuración no se puede usar. Lleva todos los errores encontrados."""

    def __init__(self, errores: list[str]):
        super().__init__("\n".join(errores))
        self.errores = errores


def _resolver(ruta: Path, info: ValidationInfo) -> Path:
    """Expande `~` y resuelve la ruta relativa al directorio del fichero de configuración."""
    base = (info.context or {}).get("base", Path.cwd())
    return base / ruta.expanduser()


def _existe(ruta: Path) -> Path:
    if not ruta.exists():
        raise PydanticCustomError("ruta_inexistente", "no existe {ruta}", {"ruta": str(ruta)})
    return ruta


def _es_ejecutable(ruta: Path) -> Path:
    if not (ruta.is_file() and os.access(ruta, os.X_OK)):
        raise PydanticCustomError(
            "binario_no_ejecutable", "no existe {ruta} o no es ejecutable", {"ruta": str(ruta)}
        )
    return ruta


Ruta = Annotated[Path, AfterValidator(_resolver)]
RutaExistente = Annotated[Ruta, AfterValidator(_existe)]
Ejecutable = Annotated[Ruta, AfterValidator(_es_ejecutable)]


PROMPT_PERSONA = "prompt.txt"
AUDIO_REFERENCIA = "referencia.wav"
TRANSCRIPCION_REFERENCIA = "referencia.txt"
HUECO_NOMBRE = "{nombre}"


def _es_carpeta_de_persona(carpeta: Path) -> Path:
    if not carpeta.is_dir():
        raise PydanticCustomError(
            "persona_inexistente", "no existe la carpeta {ruta}", {"ruta": str(carpeta)}
        )
    ficheros = (PROMPT_PERSONA, AUDIO_REFERENCIA, TRANSCRIPCION_REFERENCIA)
    problemas = [f"falta {f}" for f in ficheros if not (carpeta / f).is_file()]
    prompt = carpeta / PROMPT_PERSONA
    if prompt.is_file() and HUECO_NOMBRE not in prompt.read_text():
        problemas.append(f"{PROMPT_PERSONA} no tiene el hueco {HUECO_NOMBRE}")
    if problemas:
        raise PydanticCustomError(
            "persona_incompleta",
            "{problemas} en {ruta}",
            {"problemas": "; ".join(problemas), "ruta": str(carpeta)},
        )
    return carpeta


CarpetaDePersona = Annotated[Ruta, AfterValidator(_es_carpeta_de_persona)]


class _Seccion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Servidor(_Seccion):
    """Cómo lanzar el servidor de un puerto de modelo."""

    binario: Ejecutable
    modelo: RutaExistente
    dispositivo: Literal["vulkan", "cpu"] = "vulkan"
    args_extra: list[str] = []
    entorno: dict[str, str] = {}


class ServidorQwentts(Servidor):
    """tts-server de qwentts.cpp: además del talker (`modelo`) exige el codec."""

    codec: RutaExistente


class _PuertoDeModelo(_Seccion):
    url: AnyHttpUrl
    servidor: Servidor


class Falso(_Seccion):
    """Adaptador de prueba: sin GPU ni red."""

    tipo: Literal["falso"]


TOKENS_DE_CONTEXTO_POR_DEFECTO = 8192
"""El contexto con el que se lanza llama-server (`-c`)."""


class _ConContexto(_Seccion):
    contexto: int = Field(
        default=TOKENS_DE_CONTEXTO_POR_DEFECTO, gt=RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA
    )
    """Tokens de contexto del LLM: el prompt y la respuesta tienen que caber en ellos."""


class LlmOpenai(_PuertoDeModelo, _ConContexto):
    tipo: Literal["openai"]


class LlmFalso(Falso, _ConContexto):
    """El LLM de prueba, con el mismo límite de contexto que el de verdad."""


class SttParakeet(_PuertoDeModelo):
    tipo: Literal["parakeet"]


class TtsQwentts(_PuertoDeModelo):
    tipo: Literal["qwentts"]
    servidor: ServidorQwentts


class VadSilero(_Seccion):
    tipo: Literal["silero"] = "silero"


class TurnoSmartTurn(_Seccion):
    tipo: Literal["smart_turn"] = "smart_turn"


class TransporteSmallWebrtc(_Seccion):
    tipo: Literal["smallwebrtc"] = "smallwebrtc"


VARIABLE_DE_LA_CREDENCIAL = {
    "suscripcion": "CLAUDE_CODE_OAUTH_TOKEN",
    "api_key": "ANTHROPIC_API_KEY",
}
"""De qué variable de entorno sale cada credencial del Agente delegado `claude`.

El token de la suscripción (Pro/Max) se genera con `claude setup-token`.
"""


class AgenteClaude(_Seccion):
    tipo: Literal["claude"]
    credencial: Literal["suscripcion", "api_key"]
    max_turns: PositiveInt
    max_budget_usd: PositiveFloat
    herramientas_permitidas: list[str]

    @property
    def variable_de_la_credencial(self) -> str:
        """La variable de entorno con el secreto. Los secretos nunca van en config.toml."""
        return VARIABLE_DE_LA_CREDENCIAL[self.credencial]

    @model_validator(mode="after")
    def _con_la_credencial(self, info: ValidationInfo) -> "AgenteClaude":
        entorno = (info.context or {}).get("entorno", os.environ)
        if not entorno.get(variable := self.variable_de_la_credencial):
            raise PydanticCustomError(
                "secreto_ausente",
                "la credencial {credencial} necesita la variable de entorno {variable}",
                {"credencial": self.credencial, "variable": variable},
            )
        return self


class Web(_Seccion):
    host: str = "127.0.0.1"
    puerto: int = Field(default=8000, ge=1, le=65535)


class Persona(_Seccion):
    """Carpeta con el system prompt, el audio de referencia de la voz y su transcripción."""

    carpeta: CarpetaDePersona

    @property
    def prompt(self) -> Path:
        return self.carpeta / PROMPT_PERSONA

    @property
    def audio_referencia(self) -> Path:
        return self.carpeta / AUDIO_REFERENCIA

    @property
    def transcripcion_referencia(self) -> Path:
        return self.carpeta / TRANSCRIPCION_REFERENCIA


# Registro cerrado de adaptadores por puerto.
Llm = Annotated[LlmOpenai | LlmFalso, Field(discriminator="tipo")]
Stt = Annotated[SttParakeet | Falso, Field(discriminator="tipo")]
Tts = Annotated[TtsQwentts | Falso, Field(discriminator="tipo")]
AgenteDelegado = Annotated[AgenteClaude | Falso, Field(discriminator="tipo")]
Vad = Annotated[VadSilero | Falso, Field(discriminator="tipo")]
Turno = Annotated[TurnoSmartTurn | Falso, Field(discriminator="tipo")]


class PuertoConServidor(StrEnum):
    """Los puertos con servidor de modelos: cada uno es su sección de `config.toml`."""

    LLM = "llm"
    STT = "stt"
    TTS = "tts"


class Configuracion(_Seccion):
    nombre_producto: str = Field(min_length=1)
    persona: Persona
    llm: Llm
    stt: Stt
    tts: Tts
    vad: Vad = VadSilero()
    turno: Turno = TurnoSmartTurn()
    transporte: TransporteSmallWebrtc = TransporteSmallWebrtc()
    agente_delegado: AgenteDelegado
    web: Web = Web()

    @property
    def system_prompt(self) -> str:
        """El prompt de la Persona con `nombre_producto` en el hueco `{nombre}`.

        Se rellena con `replace` y no con `str.format`: el prompt puede llevar otras llaves.
        """
        prompt = self.persona.prompt.read_text().strip()
        return prompt.replace(HUECO_NOMBRE, self.nombre_producto)


def cargar(ruta: Path) -> Configuracion:
    """Lee y valida la configuración. Lanza `ConfiguracionInvalida` con todos los errores."""
    try:
        datos = tomllib.loads(ruta.read_text())
    except OSError as error:
        raise ConfiguracionInvalida([f"{ruta}: no se puede leer ({error.strerror})"]) from error
    except tomllib.TOMLDecodeError as error:
        raise ConfiguracionInvalida([f"{ruta}: TOML mal formado ({error})"]) from error
    try:
        return Configuracion.model_validate(datos, context={"base": ruta.parent.absolute()})
    except ValidationError as error:
        raise ConfiguracionInvalida(_describir(error, datos)) from error


def cargar_web(ruta: Path) -> Web:
    """Lee solo `[web]`: dónde escucha el backend.

    Para los clientes del backend (la tecla global), que no lanzan nada y pueden
    correr sin los secretos del backend, p. ej. desde un bind del escritorio.
    """
    try:
        datos = tomllib.loads(ruta.read_text())
    except OSError as error:
        raise ConfiguracionInvalida([f"{ruta}: no se puede leer ({error.strerror})"]) from error
    except tomllib.TOMLDecodeError as error:
        raise ConfiguracionInvalida([f"{ruta}: TOML mal formado ({error})"]) from error
    try:
        return Web.model_validate(datos.get("web", {}))
    except ValidationError as error:
        raise ConfiguracionInvalida(_describir(error, datos.get("web", {}))) from error


def _describir(error: ValidationError, datos: dict) -> list[str]:
    return [
        f"{_clave(detalle['loc'], datos)}: {detalle['msg']}"
        for detalle in error.errors(include_url=False)
    ]


def _clave(loc: tuple, datos: dict) -> str:
    """La clave tal como se escribe en el TOML, sin la etiqueta de la unión de `tipo`."""
    partes, nodo = [], datos
    for parte in loc:
        if isinstance(nodo, dict) and parte not in nodo and nodo.get("tipo") == parte:
            continue
        partes.append(str(parte))
        nodo = nodo.get(parte) if isinstance(nodo, dict) else None
    return ".".join(partes)
