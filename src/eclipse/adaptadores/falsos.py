"""Adaptadores `tipo = "falso"` del LLM, el STT, el TTS, el VAD, el detector de turnos y el
Agente delegado: sin GPU ni red.

Son servicios de Pipecat de verdad con lo mínimo sustituido, así que el Bucle de
voz corre igual que en producción. Cada uno sigue un `guion` que se puede fijar
desde fuera (los tests de la costura 1); con el guion agotado usan una respuesta
por defecto, para poder desarrollar la interfaz sin modelos.
"""

import asyncio
import json
import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any

import numpy as np
from openai.types.chat.chat_completion_chunk import (
    ChatCompletionChunk,
    Choice,
    ChoiceDelta,
    ChoiceDeltaToolCall,
    ChoiceDeltaToolCallFunction,
)
from pipecat.audio.turn.smart_turn.base_smart_turn import BaseSmartTurn
from pipecat.audio.vad.vad_analyzer import VADAnalyzer, VADParams
from pipecat.frames.frames import (
    Frame,
    TranscriptionFinalizedFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
)
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.utils.time import time_now_iso8601

from eclipse.adaptadores.llm import LlmLocal
from eclipse.delegacion import Resultado

TRANSCRIPCION_POR_DEFECTO = "Esto es una transcripción de prueba."
RESPUESTA_POR_DEFECTO = "Esto es una respuesta de prueba."
RESULTADO_POR_DEFECTO = Resultado(ok=True, texto="Esto es el resultado de una Delegación de prueba.")


@dataclass(frozen=True)
class ConRazonamiento:
    """Una respuesta del `guion` precedida de razonamiento en `reasoning_content`."""

    razonamiento: str
    texto: str


@dataclass(frozen=True)
class LlamadaATool:
    """Una respuesta del `guion` que es una tool call, sin texto.

    Llega en dos trozos, como de llama-server: primero el nombre y después los argumentos.
    """

    nombre: str
    argumentos: dict


class LlmFalso(LlmLocal):
    """El servicio de LLM de producción con un cliente HTTP falso.

    Corre el bucle de streaming real (y el filtro del razonamiento de
    `LlmLocal`); solo se sustituye `create_client`. Cada entrada del `guion` es
    una respuesta completa (texto, `ConRazonamiento` o `LlamadaATool`), que se manda
    palabra a palabra.
    """

    def __init__(self, *, system_instruction: str, retraso_entre_trozos: float = 0.01):
        self.guion: list[str | ConRazonamiento | LlamadaATool] = []
        self.peticiones: list[dict] = []
        """Cada petición tal como se habría mandado al servidor (`messages`, `tools`…)."""
        self.retraso_entre_trozos = retraso_entre_trozos
        super().__init__(url="http://falso", system_instruction=system_instruction)

    def create_client(self, *args, **kwargs):
        return _ClienteFalso(self)

    def _siguiente_respuesta(self, peticion: dict) -> "_Stream":
        self.peticiones.append(peticion)
        respuesta = self.guion.pop(0) if self.guion else RESPUESTA_POR_DEFECTO
        if isinstance(respuesta, LlamadaATool):
            return _Stream(_trozos_de_la_llamada(respuesta), self.retraso_entre_trozos)
        trozos = []
        if isinstance(respuesta, ConRazonamiento):
            trozos += [_trozo(reasoning_content=p) for p in _palabras(respuesta.razonamiento)]
            respuesta = respuesta.texto
        trozos += [_trozo(content=palabra) for palabra in _palabras(respuesta)]
        return _Stream(trozos, self.retraso_entre_trozos)


def _trozos_de_la_llamada(llamada: LlamadaATool) -> list[ChatCompletionChunk]:
    def trozo(funcion: ChoiceDeltaToolCallFunction, **campos) -> ChatCompletionChunk:
        return _trozo(tool_calls=[ChoiceDeltaToolCall(index=0, function=funcion, **campos)])

    return [
        trozo(ChoiceDeltaToolCallFunction(name=llamada.nombre), id="llamada-1", type="function"),
        trozo(ChoiceDeltaToolCallFunction(arguments=json.dumps(llamada.argumentos))),
    ]


def _palabras(texto: str) -> list[str]:
    return re.findall(r"\S+\s*", texto)


def _trozo(**delta) -> ChatCompletionChunk:
    # `reasoning_content` no es un campo de OpenAI: llama-server lo añade al delta.
    return ChatCompletionChunk(
        id="falso",
        choices=[Choice(index=0, delta=ChoiceDelta(**delta), finish_reason=None)],
        created=0,
        model="falso",
        object="chat.completion.chunk",
    )


class _Stream:
    def __init__(self, trozos: list[ChatCompletionChunk], retraso: float):
        self._trozos, self._retraso = trozos, retraso

    def __aiter__(self):
        return self._generar()

    async def _generar(self):
        for trozo in self._trozos:
            await asyncio.sleep(self._retraso)
            yield trozo

    async def close(self):
        pass


class _ClienteFalso:
    """Lo que usa `BaseOpenAILLMService` de `AsyncOpenAI`: `chat.completions.create` y `close`."""

    def __init__(self, llm: LlmFalso):
        self.chat = self
        self.completions = self
        self._llm = llm

    async def create(self, **peticion) -> _Stream:
        return self._llm._siguiente_respuesta(peticion)

    async def close(self):
        pass


class SttFalso(SegmentedSTTService):
    """Transcribe cada segmento de voz con la siguiente entrada del `guion`.

    Una entrada vacía es un segmento sin palabras: no hay transcripción, solo el
    aviso de que el segmento ya está transcrito.
    """

    def __init__(self):
        super().__init__(settings=STTSettings(model=None, language=None))
        self.guion: list[str] = []

    @property
    def wants_wav_segments(self) -> bool:
        return False

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        texto = self.guion.pop(0) if self.guion else TRANSCRIPCION_POR_DEFECTO
        if texto:
            yield TranscriptionFrame(texto, "", time_now_iso8601())
        else:
            yield TranscriptionFinalizedFrame()


class TtsFalso(TTSService):
    """Convierte cada frase en silencio, de una duración proporcional a sus palabras.

    `textos` guarda lo que llegó al TTS, frase a frase.
    """

    FRECUENCIA = 24000

    def __init__(self, *, segundos_por_palabra: float = 0.05):
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            sample_rate=self.FRECUENCIA,
            settings=TTSSettings(model=None, voice=None, language=None),
        )
        self.textos: list[str] = []
        self.segundos_por_palabra = segundos_por_palabra

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        self.textos.append(text)
        muestras = int(self.FRECUENCIA * self.segundos_por_palabra * max(1, len(text.split())))
        audio = b"\0" * muestras * 2
        paso = self.FRECUENCIA * 2 // 50  # trozos de 20 ms
        for inicio in range(0, len(audio), paso):
            yield TTSAudioRawFrame(
                audio[inicio : inicio + paso], self.FRECUENCIA, 1, context_id=context_id
            )


class VadFalso(VADAnalyzer):
    """Oye voz en cuanto llega algo distinto del silencio (el micro falso de la costura 1 manda un tono)."""

    def __init__(self):
        # Sin umbral de volumen: el falso decide solo por la confianza.
        super().__init__(params=VADParams(min_volume=0))

    def num_frames_required(self) -> int:
        return int(self.sample_rate * 0.02)

    def voice_confidence(self, buffer: bytes) -> float:
        return 1.0 if any(buffer) else 0.0


class DetectorDeTurnoFalso(BaseSmartTurn):
    """Smart Turn con los veredictos fijados desde el test.

    Cada vez que el usuario deja de hablar, toma el siguiente de `veredictos`
    (True = la frase está completa); agotados, la da por completa.
    """

    def __init__(self):
        super().__init__()
        self.veredictos: list[bool] = []

    def _predict_endpoint(self, audio_array: np.ndarray) -> dict[str, Any]:
        completa = self.veredictos.pop(0) if self.veredictos else True
        return {"prediction": int(completa), "probability": 1.0 if completa else 0.0}


class AgenteDelegadoFalso:
    """Contesta cada encargo con la siguiente entrada del `guion`, tras `segundos` de trabajo.

    Una excepción en el `guion` es un agente que se rompe: se lanza en vez de
    devolver un Resultado. `encargos` guarda lo que se le ha encargado, en orden.
    """

    nombre = "Agente falso"

    def __init__(self, *, segundos: float = 0.0):
        self.guion: list[Resultado | Exception] = []
        self.encargos: list[str] = []
        self.segundos = segundos

    async def ejecutar(self, encargo: str) -> Resultado:
        self.encargos.append(encargo)
        resultado = self.guion.pop(0) if self.guion else RESULTADO_POR_DEFECTO
        await asyncio.sleep(self.segundos)
        if isinstance(resultado, Exception):
            raise resultado
        return resultado
