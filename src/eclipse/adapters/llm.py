"""LLM `type = "openai"`: any server with OpenAI's chat API (llama-server).

The reasoning filter is `NvidiaLLMService`'s: it splits `reasoning_content`
(or `reasoning`) from the delta and a leading `<think>…</think>`, and emits them
as `LLMThought*Frame`. Those frames reach neither the TTS nor, with
`append_to_context` false (the default), the history. It is the third layer
against the chain of thought, after the `--jinja` template and llama's
`--reasoning off` flags.
"""

import asyncio

from openai import APITimeoutError
from pipecat.frames.frames import Frame, LLMFullResponseEndFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.nvidia.llm import NvidiaLLMService

from eclipse.adapters import deadline
from eclipse.adapters.deadline import OnDeadline, deadline_missed
from eclipse.thresholds import CONTEXT_RESERVED_FOR_RESPONSE

MODEL = "local"
"""llama-server serves a single model and ignores the request's `model`."""

class LocalLlm(NvidiaLLMService):
    """Local LLM with the OpenAI API and the reasoning filter."""

    # llama-server with `--jinja` applies the model's template, which only knows `system`.
    supports_developer_role = False

    def __init__(
        self,
        *,
        url: str,
        system_instruction: str,
        on_deadline: OnDeadline | None = None,
    ):
        super().__init__(
            base_url=f"{url.rstrip('/')}/v1",
            settings=NvidiaLLMService.Settings(
                model=MODEL,
                system_instruction=system_instruction,
                # The response doesn't go beyond what Context trimming leaves free.
                # llama-server reads `max_tokens`, not `max_completion_tokens`.
                max_tokens=CONTEXT_RESERVED_FOR_RESPONSE,
            ),
        )
        self._on_deadline = on_deadline
        """Past the deadline, the server counts as crashed (the supervisor restarts it)."""

    def create_client(self, *args, **kwargs):
        # No retries: a hung server is a crash and the supervisor handles it.
        return super().create_client(*args, **kwargs).with_options(timeout=deadline.DEADLINE_S, max_retries=0)

    async def _process_context(self, context: LLMContext):
        # The OpenAI client raises its own `APITimeoutError`, which Pipecat doesn't
        # treat as a timeout (`on_completion_timeout`) but as any other error.
        try:
            await super()._process_context(context)
        except APITimeoutError:
            deadline_missed(self._on_deadline, "llama-server", "respondido")
            raise

    async def push_frame(self, frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM):
        # On an interruption, Pipecat cancels the generation and its `finally` emits the
        # end of the response *before* passing the Interruption to the TTS. The TTS takes
        # it as «no more text is coming» and says what it had half done: the discarded
        # response would be heard. The end of a cancelled response is not emitted.
        #
        # Exception to «domain rules go in their own processors»: it is a rule of the
        # Interruption, but only here, in the task that generates, is it known that the
        # generation is being cancelled. A separate processor would get the end through
        # its queue without being able to tell it from that of a complete response.
        task = asyncio.current_task()
        if isinstance(frame, LLMFullResponseEndFrame) and task and task.cancelling():
            return
        await super().push_frame(frame, direction)
