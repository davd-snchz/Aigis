"""Push-to-talk end to end with the real adapters.

Seam 2: the running backend with the fake model servers, which speak the API of
the real ones (parakeet-server, llama-server and tts-server), and a WebRTC
device that presses, speaks and releases.
"""

import asyncio

from eclipse.adapters import deadline
from eclipse.model_servers import PERSONA_VOICE
from eclipse.thresholds import CONTEXT_RESERVED_FOR_RESPONSE
from tests.backend.backend import running_backend, wait_until
from tests.backend.test_crashes import kill


async def turn(installation, backend):
    device = await backend.connect_device()
    await backend.wait_for_state("despierto")
    await wait_until(lambda: device.states()[-1:] == ["reposo"])
    device.press()
    await wait_until(lambda: device.states()[-1:] == ["escuchando"])
    device.release()
    return device


async def test_on_release_the_client_receives_the_transcribed_phrase(installation):
    installation.config["llm"] = {"type": "fake"}
    installation.config["tts"] = {"type": "fake"}
    installation.create_file("control/parakeet-server.text", "hola qué tal")
    async with running_backend(installation) as backend:
        device = await turn(installation, backend)
        await wait_until(lambda: device.rtvi_messages("user-transcription"))

    [transcript] = device.rtvi_messages("user-transcription")
    assert transcript["text"] == "hola qué tal"
    [request] = installation.log("transcription")
    assert request["format"] == "wav"


async def test_the_llm_response_is_heard_in_the_persona_voice(installation):
    installation.create_file("control/parakeet-server.text", "hola qué tal")
    installation.create_file("control/llama-server.response", "Hola. Todo bien por aquí.")
    async with running_backend(installation) as backend:
        device = await turn(installation, backend)
        await wait_until(lambda: device.states()[-1:] == ["reposo"] and len(installation.log("speech")) == 2)

    [request] = installation.log("chat")
    assert request["messages"][0]["role"] == "system"
    assert request["messages"][-1] == {"role": "user", "content": "hola qué tal"}
    assert request["stream"] is True
    # The response fits in what Context trimming leaves free.
    assert request["max_tokens"] == CONTEXT_RESERVED_FOR_RESPONSE
    speech = installation.log("speech")
    assert [s["input"] for s in speech] == ["Hola.", "Todo bien por aquí."]
    assert all(s["voice"] == PERSONA_VOICE and s["response_format"] == "pcm" for s in speech)
    assert device.states()[-3:] == ["pensando", "hablando", "reposo"]
    assert device.samples_with_sound > 0


async def test_while_waking_press_and_speak_do_nothing(installation):
    installation.create_file("control/parakeet-server.text", "hola qué tal")
    installation.control("llama-server", "loading")
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await wait_until(lambda: device.states()[-1:] == ["despertando"])
        await wait_until(lambda: device._channel.readyState == "open")
        device.press()
        await asyncio.sleep(0.3)
        device.release()
        await asyncio.sleep(0.5)

        assert installation.log("transcription") == []
        assert device.states()[-1:] == ["despertando"]


async def test_pressing_while_asleep_wakes(installation):
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")
        await backend.http.post("/api/dormir")
        await wait_until(lambda: device.states()[-1:] == ["dormido"])

        device.press()

        await backend.wait_for_state("despierto")


async def test_if_a_server_crashes_while_it_speaks_the_turn_is_lost(installation):
    phrase = "Esta es una frase bastante larga que tarda varios segundos en decirse entera. "
    installation.create_file("control/parakeet-server.text", "cuéntame algo")
    installation.create_file("control/llama-server.response", phrase * 4)
    async with running_backend(installation) as backend:
        device = await turn(installation, backend)
        await wait_until(lambda: device.states()[-1:] == ["hablando"])

        kill(installation, "parakeet-server")
        await backend.wait_for_state("despertando")
        # The whole response lasts more than 5 s; going quiet doesn't.
        await wait_until(lambda: device.states()[-1:] == ["reposo"], timeout_s=1)
        await asyncio.sleep(0.3)
        played = device.samples_with_sound
        await asyncio.sleep(1)

        assert device.samples_with_sound == played, "the assistant has gone quiet"
        assert len(installation.log("chat")) == 1, "and doesn't resume the Turn"


async def test_if_the_stt_does_not_answer_in_time_it_counts_as_a_crash(installation, monkeypatch):
    monkeypatch.setattr(deadline, "DEADLINE_S", 0.3)
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")
        await wait_until(lambda: device.states()[-1:] == ["reposo"])
        installation.control("parakeet-server", "hangs")

        device.press()
        await wait_until(lambda: device.states()[-1:] == ["escuchando"])
        device.release()

        await backend.wait_for_state("despertando")


async def test_if_the_tts_does_not_answer_in_time_it_counts_as_a_crash(installation, monkeypatch):
    monkeypatch.setattr(deadline, "DEADLINE_S", 0.3)
    installation.create_file("control/parakeet-server.text", "hola")
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")
        await wait_until(lambda: device.states()[-1:] == ["reposo"])
        installation.control("tts-server", "hangs")

        device.press()
        await wait_until(lambda: device.states()[-1:] == ["escuchando"])
        device.release()

        await backend.wait_for_state("despertando")


async def test_if_the_llm_does_not_answer_in_time_it_counts_as_a_crash(installation, monkeypatch):
    monkeypatch.setattr(deadline, "DEADLINE_S", 0.3)
    installation.create_file("control/parakeet-server.text", "hola")
    async with running_backend(installation) as backend:
        device = await backend.connect_device()
        await backend.wait_for_state("despierto")
        await wait_until(lambda: device.states()[-1:] == ["reposo"])
        installation.control("llama-server", "hangs")

        device.press()
        await wait_until(lambda: device.states()[-1:] == ["escuchando"])
        device.release()

        await backend.wait_for_state("despertando")
