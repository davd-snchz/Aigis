"""Context trimming: the history always fits in the LLM's context.

The history is Pipecat's context (`LLMContext`). Before each request to the LLM
the oldest Turns are dropped until the system prompt, the history and the
reserve for the response fit in the LLM's context tokens.
"""

import json
import math
from functools import partial

from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema

from pipecat.frames.frames import Frame, LLMContextFrame
from pipecat.processors.aggregators.llm_context import LLMContextMessage
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame

from eclipse.protocol import merge_message
from eclipse.thresholds import CHARS_PER_TOKEN, CONTEXT_RESERVED_FOR_RESPONSE


def estimated_tokens(messages: list[LLMContextMessage]) -> int:
    """Tokens the messages take up, estimated from the length of their JSON.

    It counts the text, the roles, the tool calls and the structure of each message.
    """
    return sum(
        math.ceil(len(json.dumps(m, ensure_ascii=False, default=str)) / CHARS_PER_TOKEN)
        for m in messages
    )


class ContextTrimming(FrameProcessor):
    """Sits right before the LLM and trims the history that reaches it.

    It drops whole Turns, starting with the oldest. The system prompt is not in
    the history (the LLM adds it), but it counts towards the limit, and so do
    the tool definitions. The most recent Turn is never dropped: without it
    there is nothing to answer.
    """

    def __init__(self, *, system_prompt: str, context: int):
        super().__init__()
        system = {"role": "system", "content": system_prompt}
        self._budget = context - CONTEXT_RESERVED_FOR_RESPONSE - estimated_tokens([system])

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            budget = self._budget - _tool_tokens(frame.context.tools)
            frame.context.transform_messages(partial(_trim, budget=budget))
        await self.push_frame(frame, direction)


def _trim(messages: list[LLMContextMessage], *, budget: int) -> list[LLMContextMessage]:
    blocks = _by_turn(messages)
    while len(blocks) > 1 and estimated_tokens(_join(blocks)) > budget:
        blocks.pop(0)
    return _join(blocks)


def _tool_tokens(tools: object) -> int:
    """Tokens of the tool definitions, which go in every request."""
    if not isinstance(tools, ToolsSchema):
        return 0
    return estimated_tokens(
        [{"type": "function", "function": t.to_default_dict()} for t in tools.standard_tools]
    )


class TurnMerge(FrameProcessor):
    """Sits before the LLM and merges consecutive user Turns into one.

    If the user interrupts while the assistant is thinking, the response is
    discarded without a trace and the history is left with two user Turns in a
    row: the new one completes the previous one, so they are sent as a single
    message.
    """

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame) and direction == FrameDirection.DOWNSTREAM:
            before = len(frame.context.get_messages())
            frame.context.transform_messages(merge_user_turns)
            messages = frame.context.get_messages()
            if len(messages) < before:
                await self.push_frame(
                    RTVIServerMessageFrame(data=merge_message(messages[-1]["content"]))
                )
        await self.push_frame(frame, direction)


def merge_user_turns(messages: list[LLMContextMessage]) -> list[LLMContextMessage]:
    merged: list[LLMContextMessage] = []
    for message in messages:
        if merged and _is_user_text(message) and _is_user_text(merged[-1]):
            previous = merged[-1]["content"].rstrip()
            merged[-1] = {"role": "user", "content": f"{previous} {message['content'].lstrip()}"}
        else:
            merged.append(message)
    return merged


def _is_user_text(message: LLMContextMessage) -> bool:
    return (
        isinstance(message, dict)
        and message.get("role") == "user"
        and isinstance(message.get("content"), str)
    )


def _by_turn(messages: list[LLMContextMessage]) -> list[list[LLMContextMessage]]:
    """Groups the history into blocks that start with a user Turn.

    Each block carries the user's Turn and everything that came after it until
    the next one: the assistant's response, its tool calls and the results.
    Dropping whole blocks never leaves a split Turn or a tool call without its
    result, and the remaining history always starts with the user.
    """
    blocks: list[list[LLMContextMessage]] = []
    for message in messages:
        if not blocks or (isinstance(message, dict) and message.get("role") == "user"):
            blocks.append([])
        blocks[-1].append(message)
    return blocks


def _join(blocks: list[list[LLMContextMessage]]) -> list[LLMContextMessage]:
    return [message for block in blocks for message in block]
