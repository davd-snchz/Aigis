"""Configuración del backend: un único `config.toml`, validado al arrancar.

Cada puerto es una sección con un `tipo` contra un registro cerrado (una unión
discriminada): cambiar de pieza es cambiar ese valor. Los umbrales del dominio
no son configuración; viven en `aigis.umbrales`.
"""

import os
import tomllib
from pathlib import Path
from typing import Annotated, Literal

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
)
from pydantic_core import PydanticCustomError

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


class _Seccion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Servidor(_Seccion):
    """Cómo lanzar el servidor de un puerto de modelo."""

    binario: Ejecutable
    modelo: RutaExistente
    dispositivo: Literal["vulkan", "cpu"] = "vulkan"
    args_extra: list[str] = []
    entorno: dict[str, str] = {}


class _PuertoDeModelo(_Seccion):
    url: AnyHttpUrl
    servidor: Servidor


class Falso(_Seccion):
    """Adaptador de prueba: sin GPU ni red."""

    tipo: Literal["falso"]


class LlmOpenai(_PuertoDeModelo):
    tipo: Literal["openai"]


class SttParakeet(_PuertoDeModelo):
    tipo: Literal["parakeet"]


class TtsQwentts(_PuertoDeModelo):
    tipo: Literal["qwentts"]


class VadSilero(_Seccion):
    tipo: Literal["silero"] = "silero"


class TurnoSmartTurn(_Seccion):
    tipo: Literal["smart_turn"] = "smart_turn"


class TransporteSmallWebrtc(_Seccion):
    tipo: Literal["smallwebrtc"] = "smallwebrtc"


class AgenteClaude(_Seccion):
    tipo: Literal["claude"]
    max_turns: PositiveInt
    max_budget_usd: PositiveFloat
    herramientas_permitidas: list[str]


class Web(_Seccion):
    host: str = "127.0.0.1"
    puerto: int = Field(default=8000, ge=1, le=65535)


class Persona(_Seccion):
    carpeta: Path


# Registro cerrado de adaptadores por puerto.
Llm = Annotated[LlmOpenai | Falso, Field(discriminator="tipo")]
Stt = Annotated[SttParakeet | Falso, Field(discriminator="tipo")]
Tts = Annotated[TtsQwentts | Falso, Field(discriminator="tipo")]
AgenteDelegado = Annotated[AgenteClaude | Falso, Field(discriminator="tipo")]


class Configuracion(_Seccion):
    nombre_producto: str = Field(min_length=1)
    persona: Persona
    llm: Llm
    stt: Stt
    tts: Tts
    vad: VadSilero = VadSilero()
    turno: TurnoSmartTurn = TurnoSmartTurn()
    transporte: TransporteSmallWebrtc = TransporteSmallWebrtc()
    agente_delegado: AgenteDelegado
    web: Web = Web()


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
