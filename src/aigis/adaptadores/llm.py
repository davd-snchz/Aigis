"""LLM `tipo = "openai"`: cualquier servidor con la API de chat de OpenAI (llama-server).

El filtro del razonamiento es el de `NvidiaLLMService`: separa `reasoning_content`
(o `reasoning`) del delta y un `<think>…</think>` inicial, y los emite como
`LLMThought*Frame`. Esos frames no llegan al TTS ni, con `append_to_context`
falso (el valor por defecto), al historial. Es la tercera capa contra el chain
of thought, tras la plantilla de `--jinja` y los flags `--reasoning off` de llama.
"""

from pipecat.services.nvidia.llm import NvidiaLLMService

MODELO = "local"
"""llama-server sirve un único modelo e ignora el `model` de la petición."""


class LlmLocal(NvidiaLLMService):
    """LLM local con API OpenAI y el filtro del razonamiento."""

    # llama-server con `--jinja` aplica la plantilla del modelo, que solo conoce `system`.
    supports_developer_role = False

    def __init__(self, *, url: str, system_instruction: str):
        super().__init__(
            base_url=f"{url.rstrip('/')}/v1",
            settings=NvidiaLLMService.Settings(model=MODELO, system_instruction=system_instruction),
        )
