"""If a model server crashes in the middle of a Turn, that Turn is lost.

The connection reports it, when it sees the supervisor leave awake; here the
Voice loop is told directly.
"""


async def test_the_turn_in_progress_does_not_resume_and_the_history_keeps_only_what_was_said(voice):
    voice.tts.seconds_per_word = 0.2
    voice.stt.script.append("cuéntame algo")
    voice.llm.script.append("Primera frase. Segunda frase, que ya no llega a decirse entera.")
    await voice.press()
    await voice.release()
    await voice.wait_until(lambda: "hablando" in voice.states)
    await voice.let_run(0.6)  # «Primera frase.» has already played (0.4 s)

    await voice.loop.lose_turn()
    await voice.wait_until(lambda: voice.states[-1] == "reposo")
    await voice.let_run(0.5)

    user, assistant = voice.history
    assert user == {"role": "user", "content": "cuéntame algo"}
    assert assistant["content"].startswith("Primera frase.")
    assert "Segunda" not in assistant["content"]
    assert len(voice.llm_requests) == 1
