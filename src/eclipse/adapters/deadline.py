"""The model servers' deadline: past it, the server counts as crashed.

The LLM, STT and TTS adapters share it. Missing it counts as a crash: the
adapter reports it with `on_deadline(reason)` and the supervisor kills and
restarts the server.
"""

from collections.abc import Callable

DEADLINE_S = 10
"""Limit to receive the first chunk of a response and between chunks (in the
STT, for the whole transcription).

Well above normal: llama-server gives the first token in under a second with
the prompt cached, Parakeet transcribes in ~50 ms on the GPU (~150 ms on the
CPU) and qwentts.cpp starts sending audio within a few hundred ms.
"""

OnDeadline = Callable[[str], None]
"""`on_deadline(reason)`: the server has not answered in time."""


def deadline_missed(on_deadline: OnDeadline | None, server: str, what: str) -> str:
    """`server` has not done `what` within the deadline: reports it (a crash) and returns the reason."""
    reason = f"{server} no ha {what} en {DEADLINE_S:g} s"
    if on_deadline:
        on_deadline(reason)
    return reason
