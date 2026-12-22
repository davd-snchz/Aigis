"""Thresholds of the domain rules.

They are decisions of the spec, not user settings: they live here as named
constants and not in `config.toml`. Changing one is a code change, with its own
commit and tests. The time margins that change what the user perceives (the
Response latency, the order of the history) live here too.
"""

# Voice loop

VAD_THRESHOLD = 0.7
"""Minimum Silero confidence to consider there is voice (Pipecat's default)."""

FALSE_INTERRUPTION_GAIN = 0.2
"""The client's playback gain while deciding whether an Interruption is false."""

WORDS_TO_CONFIRM_INTERRUPTION = 1
"""Transcribed words that confirm an Interruption in hands-free."""

CONTINUOUS_VOICE_TO_CONFIRM_INTERRUPTION_S = 1.5
"""Seconds of continuous voice that confirm an Interruption even if the STT gives no words."""

CONTEXT_RESERVED_FOR_RESPONSE = 512
"""LLM context tokens that Context trimming leaves free for the response.

Spoken responses are short: 512 tokens are several paragraphs.
"""

VOICE_END_DELAY_S = 0.15
"""How long the end of the voice segment is delayed after release.

The release arrives over the data channel before the last audio over RTP (and, in
Pipecat, the audio goes through a queue that system frames skip): without this
margin, the end of what was said would fall outside the segment the STT transcribes.
It adds to the Response latency in push-to-talk.
"""

INTERRUPTED_TURN_WAIT_S = 0.5
"""The longest wait for the assistant's interrupted Turn to be written to the history.

When an Interruption is confirmed by words in hands-free, the user's Turn is not
written until the assistant's (with its «—» mark) has been written.
"""

CHARS_PER_TOKEN = 3
"""Pessimistic estimate to count tokens without the model's tokenizer.

The usual one is 4 characters per token; with 3, trimming falls short rather than overshooting.
"""

# Delegation

IDLE_BEFORE_NOTICE_S = 1.0
"""Seconds of Idle before announcing a Delegation notice.

Leaves room for the response that is about to start and for the user who is about to answer.
"""

RESULT_CHARS_FOR_LLM = 2000
"""Characters of a Delegation's Result that the LLM reads (in the notice and in the task status tool).

About 700 tokens: plenty to summarise it out loud, and the context still fits
several long Results. The full text reaches the app.
"""

# Model server supervisor

INACTIVITY_BEFORE_SLEEP_S = 10 * 60
"""Seconds without an Active device before going Asleep."""

CRASHES_BEFORE_FAULT = 3
"""Model server crashes within the window that lead to the Fault."""

CRASH_WINDOW_S = 2 * 60
"""Window, in seconds, in which crashes are counted."""

RESTART_BACKOFF_S = 1
"""Backoff before relaunching a crashed server; it doubles with each crash within the window."""

READY_TIMEOUT_S = 180
"""Seconds a freshly launched server has to pass its health checks.

Loading the largest model on the GPU takes tens of seconds; one that has not
finished in three minutes is hung: it is killed and counts as a crash.
"""

SIGTERM_TO_SIGKILL_S = 5
"""Seconds a server has to exit after SIGTERM before it gets SIGKILL."""
