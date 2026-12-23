"""The backend configuration: a single `config.toml`, validated at startup.

Each port is a section with a `type` checked against a closed registry (a
discriminated union): swapping a piece is changing that value. The domain
thresholds are not configuration; they live in `eclipse.thresholds`.
"""

import os
import tomllib
from enum import StrEnum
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
    model_validator,
)
from pydantic_core import PydanticCustomError

from eclipse.thresholds import CONTEXT_RESERVED_FOR_RESPONSE

DEFAULT_PATH = Path("config.toml")


class InvalidConfig(Exception):
    """The configuration cannot be used. It carries every error found."""

    def __init__(self, errors: list[str]):
        super().__init__("\n".join(errors))
        self.errors = errors


def _resolve(path: Path, info: ValidationInfo) -> Path:
    """Expands `~` and resolves the path relative to the configuration file's folder."""
    base = (info.context or {}).get("base", Path.cwd())
    return base / path.expanduser()


def _exists(path: Path) -> Path:
    if not path.exists():
        raise PydanticCustomError("path_not_found", "no existe {ruta}", {"ruta": str(path)})
    return path


def _is_executable(path: Path) -> Path:
    if not (path.is_file() and os.access(path, os.X_OK)):
        raise PydanticCustomError(
            "binary_not_executable", "no existe {ruta} o no es ejecutable", {"ruta": str(path)}
        )
    return path


ResolvedPath = Annotated[Path, AfterValidator(_resolve)]
ExistingPath = Annotated[ResolvedPath, AfterValidator(_exists)]
Executable = Annotated[ResolvedPath, AfterValidator(_is_executable)]


PERSONA_PROMPT = "prompt.txt"
REFERENCE_AUDIO = "referencia.wav"
REFERENCE_TRANSCRIPT = "referencia.txt"
NAME_PLACEHOLDER = "{nombre}"


def _is_persona_folder(folder: Path) -> Path:
    if not folder.is_dir():
        raise PydanticCustomError(
            "persona_not_found", "no existe la carpeta {ruta}", {"ruta": str(folder)}
        )
    files = (PERSONA_PROMPT, REFERENCE_AUDIO, REFERENCE_TRANSCRIPT)
    problems = [f"falta {f}" for f in files if not (folder / f).is_file()]
    prompt = folder / PERSONA_PROMPT
    if prompt.is_file() and NAME_PLACEHOLDER not in prompt.read_text():
        problems.append(f"{PERSONA_PROMPT} no tiene el hueco {NAME_PLACEHOLDER}")
    if problems:
        raise PydanticCustomError(
            "persona_incomplete",
            "{problemas} en {ruta}",
            {"problemas": "; ".join(problems), "ruta": str(folder)},
        )
    return folder


PersonaFolder = Annotated[ResolvedPath, AfterValidator(_is_persona_folder)]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Server(_Section):
    """How to launch the server of a model port."""

    binary: Executable
    model: ExistingPath
    device: Literal["vulkan", "cpu"] = "vulkan"
    extra_args: list[str] = []
    env: dict[str, str] = {}


class QwenttsServer(Server):
    """qwentts.cpp's tts-server: besides the talker (`model`) it requires the codec."""

    codec: ExistingPath


class _ModelPort(_Section):
    url: AnyHttpUrl
    server: Server


class Fake(_Section):
    """Test adapter: no GPU and no network."""

    type: Literal["fake"]


DEFAULT_CONTEXT_TOKENS = 8192
"""The context llama-server is launched with (`-c`)."""


class _WithContext(_Section):
    context: int = Field(default=DEFAULT_CONTEXT_TOKENS, gt=CONTEXT_RESERVED_FOR_RESPONSE)
    """LLM context tokens: the prompt and the response have to fit in them."""


class LlmOpenai(_ModelPort, _WithContext):
    type: Literal["openai"]


class FakeLlm(Fake, _WithContext):
    """The test LLM, with the same context limit as the real one."""


class SttParakeet(_ModelPort):
    type: Literal["parakeet"]


class TtsQwentts(_ModelPort):
    type: Literal["qwentts"]
    server: QwenttsServer


class VadSilero(_Section):
    type: Literal["silero"] = "silero"


class TurnSmartTurn(_Section):
    type: Literal["smart_turn"] = "smart_turn"


class TransportSmallWebrtc(_Section):
    type: Literal["smallwebrtc"] = "smallwebrtc"


CREDENTIAL_VARIABLE = {
    "subscription": "CLAUDE_CODE_OAUTH_TOKEN",
    "api_key": "ANTHROPIC_API_KEY",
}
"""Which environment variable each credential of the `claude` Delegated agent comes from.

The subscription token (Pro/Max) is generated with `claude setup-token`.
"""


class ClaudeAgent(_Section):
    type: Literal["claude"]
    credential: Literal["subscription", "api_key"]
    max_turns: PositiveInt
    max_budget_usd: PositiveFloat
    allowed_tools: list[str]

    @property
    def credential_variable(self) -> str:
        """The environment variable with the secret. Secrets never go in config.toml."""
        return CREDENTIAL_VARIABLE[self.credential]

    @model_validator(mode="after")
    def _with_the_credential(self, info: ValidationInfo) -> "ClaudeAgent":
        env = (info.context or {}).get("env", os.environ)
        if not env.get(variable := self.credential_variable):
            raise PydanticCustomError(
                "secret_missing",
                "la credencial {credencial} necesita la variable de entorno {variable}",
                {"credencial": self.credential, "variable": variable},
            )
        return self


class Web(_Section):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)


class Persona(_Section):
    """Folder with the system prompt, the voice's reference audio and its transcript."""

    folder: PersonaFolder

    @property
    def prompt(self) -> Path:
        return self.folder / PERSONA_PROMPT

    @property
    def reference_audio(self) -> Path:
        return self.folder / REFERENCE_AUDIO

    @property
    def reference_transcript(self) -> Path:
        return self.folder / REFERENCE_TRANSCRIPT


# Closed registry of adapters per port.
Llm = Annotated[LlmOpenai | FakeLlm, Field(discriminator="type")]
Stt = Annotated[SttParakeet | Fake, Field(discriminator="type")]
Tts = Annotated[TtsQwentts | Fake, Field(discriminator="type")]
DelegatedAgent = Annotated[ClaudeAgent | Fake, Field(discriminator="type")]
Vad = Annotated[VadSilero | Fake, Field(discriminator="type")]
Turn = Annotated[TurnSmartTurn | Fake, Field(discriminator="type")]


class ServerPort(StrEnum):
    """The ports with a model server: each one is its own `config.toml` section."""

    LLM = "llm"
    STT = "stt"
    TTS = "tts"


class Config(_Section):
    product_name: str = Field(min_length=1)
    source_url: AnyHttpUrl
    """Where the source code is: the client links to it (AGPL-3.0 §13)."""
    persona: Persona
    llm: Llm
    stt: Stt
    tts: Tts
    vad: Vad = VadSilero()
    turn: Turn = TurnSmartTurn()
    transport: TransportSmallWebrtc = TransportSmallWebrtc()
    delegated_agent: DelegatedAgent
    web: Web = Web()

    @property
    def system_prompt(self) -> str:
        """The Persona's prompt with `product_name` in the `{nombre}` placeholder.

        Filled with `replace` and not `str.format`: the prompt may contain other braces.
        """
        prompt = self.persona.prompt.read_text().strip()
        return prompt.replace(NAME_PLACEHOLDER, self.product_name)


def load(path: Path) -> Config:
    """Reads and validates the configuration. Raises `InvalidConfig` with every error."""
    data = _read(path)
    try:
        return Config.model_validate(data, context={"base": path.parent.absolute()})
    except ValidationError as error:
        raise InvalidConfig(_describe(error, data)) from error


def load_web(path: Path) -> Web:
    """Reads only `[web]`: where the backend listens.

    For the backend's clients (the global key), which launch nothing and can run
    without the backend's secrets, e.g. from a desktop bind.
    """
    data = _read(path).get("web", {})
    try:
        return Web.model_validate(data)
    except ValidationError as error:
        raise InvalidConfig(_describe(error, data)) from error


def _read(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text())
    except OSError as error:
        raise InvalidConfig([f"{path}: no se puede leer ({error.strerror})"]) from error
    except tomllib.TOMLDecodeError as error:
        raise InvalidConfig([f"{path}: TOML mal formado ({error})"]) from error


def _describe(error: ValidationError, data: dict) -> list[str]:
    return [
        f"{_key(detail['loc'], data)}: {detail['msg']}"
        for detail in error.errors(include_url=False)
    ]


def _key(loc: tuple, data: dict) -> str:
    """The key as written in the TOML, without the tag of the `type` union."""
    parts, node = [], data
    for part in loc:
        if isinstance(node, dict) and part not in node and node.get("type") == part:
            continue
        parts.append(str(part))
        node = node.get(part) if isinstance(node, dict) else None
    return ".".join(parts)
