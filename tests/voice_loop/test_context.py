"""Long conversations: the history is trimmed to fit in the LLM's context."""

import pytest

from eclipse.context import estimated_tokens
from eclipse.thresholds import CONTEXT_RESERVED_FOR_RESPONSE
from tests.voice_loop.seam import Seam

TEST_CONTEXT = 1000
"""The LLM's context tokens in these tests: few Turns fit."""


def _phrase(turn: int, who: str) -> str:
    """A phrase of about 30 words, different in every Turn."""
    return f"{who} {turn}: " + " ".join(["palabra"] * 30) + "."


async def _turn(voice, n: int):
    """A user Turn and the assistant's response, until both are in the history."""
    voice.stt.script.append(_phrase(n, "usuario"))
    voice.llm.script.append(_phrase(n, "asistente"))
    requests = len(voice.llm_requests)
    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: len(voice.llm_requests) > requests)
    await voice.wait_until(
        lambda: voice.history and voice.history[-1] == {
            "role": "assistant", "content": _phrase(n, "asistente")
        }
    )


async def _conversation(test_config, turns: int, context: int = TEST_CONTEXT):
    test_config.data["llm"]["context"] = context
    async with Seam(test_config.load()) as voice:
        voice.tts.seconds_per_word = 0.001
        voice.llm.chunk_delay = 0
        for n in range(1, turns + 1):
            await _turn(voice, n)
    return voice


async def test_after_many_turns_the_context_sent_stays_within_the_limit(test_config):
    voice = await _conversation(test_config, turns=30)

    assert len(voice.llm_requests) == 30
    for request in voice.llm_requests:
        assert estimated_tokens(request["messages"]) <= TEST_CONTEXT
    # The last Turn still reaches the LLM whole.
    assert voice.llm_requests[-1]["messages"][-1] == {
        "role": "user", "content": _phrase(30, "usuario")
    }


@pytest.mark.parametrize("context", [1220, 1280, 1340])
async def test_the_tools_count_too_and_the_response_still_fits(test_config, context):
    voice = await _conversation(test_config, turns=10, context=context)

    for request in voice.llm_requests:
        assert request["tools"]
        used = estimated_tokens(request["messages"]) + estimated_tokens(request["tools"])
        assert used + CONTEXT_RESERVED_FOR_RESPONSE <= context


async def test_the_system_prompt_is_still_the_first_message_after_trimming(test_config):
    test_config.prompt = "Eres {nombre}, una asistente de voz."

    voice = await _conversation(test_config, turns=10)

    last = voice.llm_requests[-1]["messages"]
    assert {"role": "user", "content": _phrase(1, "usuario")} not in last  # it was trimmed
    assert last[0] == {"role": "system", "content": "Eres Producto, una asistente de voz."}
    assert [m["role"] for m in last].count("system") == 1


async def test_the_oldest_turns_are_dropped_first_and_none_is_left_split(test_config):
    turns = 10
    voice = await _conversation(test_config, turns=turns)

    conversation = []
    for n in range(1, turns + 1):
        conversation += [
            {"role": "user", "content": _phrase(n, "usuario")},
            {"role": "assistant", "content": _phrase(n, "asistente")},
        ]
    history = voice.llm_requests[-1]["messages"][1:]
    up_to_the_last_turn = conversation[:-1]
    assert len(history) < len(up_to_the_last_turn)  # it was trimmed
    # What is left is the end of the conversation, message by message and
    # starting with a user Turn: the oldest is missing and nothing is cut.
    assert history == up_to_the_last_turn[-len(history) :]
    assert history[0]["role"] == "user"
    # And the history that is kept is trimmed the same way.
    assert voice.history == conversation[-len(voice.history) :]
    assert voice.history[0]["role"] == "user"
