"""LLM `tipo = "openai"`: cualquier servidor con la API de chat de OpenAI (llama-server).

El filtro del razonamiento es el de `NvidiaLLMService`: separa `reasoning_content`
(o `reasoning`) del delta y un `<think>…</think>` inicial, y los emite como
`LLMThought*Frame`. Esos frames no llegan al TTS ni, con `append_to_context`
falso (el valor por defecto), al historial. Es la tercera capa contra el chain
of thought, tras la plantilla de `--jinja` y los flags `--reasoning off` de llama.
"""

import asyncio
from collections.abc import Callable

from openai import APITimeoutError
from pipecat.frames.frames import Frame, LLMFullResponseEndFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.nvidia.llm import NvidiaLLMService

from aigis.umbrales import RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA

MODELO = "local"
"""llama-server sirve un único modelo e ignora el `model` de la petición."""

PLAZO_S = 10
"""Tope para recibir el primer trozo de la respuesta, y entre trozo y trozo.

Pasado, el servidor se da por caído: llama-server da el primero en menos de un
segundo con el prompt en caché.
"""


class LlmLocal(NvidiaLLMService):
    """LLM local con API OpenAI y el filtro del razonamiento."""

    # llama-server con `--jinja` aplica la plantilla del modelo, que solo conoce `system`.
    supports_developer_role = False

    def __init__(
        self,
        *,
        url: str,
        system_instruction: str,
        al_agotar_plazo: Callable[[str], None] | None = None,
    ):
        super().__init__(
            base_url=f"{url.rstrip('/')}/v1",
            settings=NvidiaLLMService.Settings(
                model=MODELO,
                system_instruction=system_instruction,
                # La respuesta no pasa de lo que el recorte del contexto le deja libre.
                # llama-server lee `max_tokens`, no `max_completion_tokens`.
                max_tokens=RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA,
            ),
        )
        self._al_agotar_plazo = al_agotar_plazo
        """Pasado el plazo, el servidor se da por caído (lo reinicia el supervisor)."""

    def create_client(self, *args, **kwargs):
        # Sin reintentos: un servidor colgado es una caída y la gestiona el supervisor.
        return super().create_client(*args, **kwargs).with_options(timeout=PLAZO_S, max_retries=0)

    async def _process_context(self, context: LLMContext):
        # El cliente de OpenAI da su propio `APITimeoutError`, que Pipecat no trata
        # como timeout (`on_completion_timeout`) sino como un error cualquiera.
        try:
            await super()._process_context(context)
        except APITimeoutError:
            if self._al_agotar_plazo:
                self._al_agotar_plazo(f"llama-server no ha respondido en {PLAZO_S} s")
            raise

    async def push_frame(self, frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM):
        # Al interrumpir, Pipecat cancela la generación y su `finally` emite el fin
        # de la respuesta *antes* de pasar la Interrupción al TTS. El TTS lo toma
        # como «ya no llega más texto» y dice lo que tenía a medias: la respuesta
        # descartada sonaría. El fin de una respuesta cancelada no se emite.
        #
        # Excepción a «las reglas del dominio van en processors propios»: es una
        # regla de la Interrupción, pero solo aquí, en la tarea que genera, se sabe
        # que la generación se está cancelando. Un processor aparte recibiría el fin
        # por su cola sin poder distinguirlo del de una respuesta completa.
        tarea = asyncio.current_task()
        if isinstance(frame, LLMFullResponseEndFrame) and tarea and tarea.cancelling():
            return
        await super().push_frame(frame, direction)
