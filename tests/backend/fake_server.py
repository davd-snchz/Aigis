"""Fake model server: it is installed as the binary in the `server` subsection.

It mimics what the backend sees of llama-server, parakeet-server and tts-server
(which flags each one requires, their health checks and the voice registry),
without models. The type comes from the binary's name. Next to the test
installation:

- `log.jsonl`: each server writes down its start (argv, env and pid), the
  voices registered with it and the signals it receives;
- `control/<binary>.loading`: while it exists, the server is loading the model
  (llama-server answers 503; the other two don't listen yet);
- `control/<binary>.ignores-sigterm`: the server doesn't exit on SIGTERM;
- `control/parakeet-server.text`: what parakeet-server transcribes (otherwise, nothing);
- `control/llama-server.response`: what llama-server answers (otherwise, «Vale.»);
- `control/llama-server.tool`: a tool call (`{"name", "arguments"}` as JSON) that
  llama-server asks for instead of answering, only once (it is deleted when used);
- `control/<binary>.hangs`: while it exists, the server stays alive but doesn't
  answer any request (like a hung server).

tts-server answers in PCM s16le at 24 kHz with a tone, not silence, so the test
can tell its audio from the filler.
"""

import json
import os
import signal
import struct
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BINARY = Path(sys.argv[0])
NAME = BINARY.name
ROOT = BINARY.resolve().parent.parent
CONTROL = ROOT / "control"
LOG = ROOT / "log.jsonl"

# Required flags of each real server (see its `--help`).
REQUIRED = {
    "llama-server": ["-m"],
    "parakeet-server": ["--model"],
    "tts-server": ["--model", "--codec"],
}
# parakeet-server only has `/health`; the other two also `/v1/models`.
WITH_MODELS = {"llama-server", "tts-server"}
WITH_VOICES = {"tts-server"}
VOICES: set[str] = set()
"""Voices registered in tts-server: as in the real one, they live only in its memory."""


def write_down(event: str, **data) -> None:
    line = json.dumps({"server": NAME, "event": event, "pid": os.getpid(), **data})
    with LOG.open("a") as log:
        log.write(line + "\n")


def flag(name: str, default: str | None = None) -> str | None:
    argv = sys.argv[1:]
    return argv[argv.index(name) + 1] if name in argv else default


def loading() -> bool:
    return (CONTROL / f"{NAME}.loading").exists()


def hang_if_told() -> None:
    while (CONTROL / f"{NAME}.hangs").exists():
        time.sleep(0.02)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        hang_if_told()
        if loading():
            return self.respond(503, {"error": {"message": "Loading model", "code": 503}})
        if self.path == "/health":
            return self.respond(200, {"status": "ok"})
        if self.path == "/v1/models" and NAME in WITH_MODELS:
            return self.respond(200, {"object": "list", "data": [{"id": NAME}]})
        self.respond(404, {"error": {"message": "File Not Found"}})

    def do_POST(self):
        hang_if_told()
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/v1/audio/transcriptions" and NAME == "parakeet-server":
            return self.transcribe(body)
        if self.path == "/v1/chat/completions" and NAME == "llama-server":
            return self.chat(json.loads(body))
        if self.path == "/v1/audio/speech" and NAME == "tts-server":
            return self.speak(json.loads(body))
        if self.path == "/v1/audio/voices" and NAME in WITH_VOICES:
            voice = json.loads(body)
            write_down("voice", voice=voice)
            VOICES.add(voice["name"])
            return self.respond(200, {"name": voice["name"], "status": "registered"})
        self.respond(404, {"error": {"message": "File Not Found"}})

    def transcribe(self, body: bytes) -> None:
        # Like parakeet-server: a multipart with the `file` field, WAV only.
        if b'name="file"' not in body:
            return self.respond(400, {"error": {"message": "missing required field 'file'"}})
        if b"RIFF" not in body or b"WAVE" not in body:
            return self.respond(400, {"error": {"message": "could not decode audio"}})
        write_down("transcription", format="wav")
        text = CONTROL / "parakeet-server.text"
        self.respond(200, {"text": text.read_text() if text.exists() else ""})

    def chat(self, request: dict) -> None:
        # Like llama-server with `stream: true`: SSE events with deltas and `[DONE]`.
        write_down(
            "chat",
            messages=request["messages"],
            stream=request.get("stream", False),
            max_tokens=request.get("max_tokens", request.get("max_completion_tokens")),
        )
        tool = CONTROL / "llama-server.tool"
        if tool.exists():
            call = json.loads(tool.read_text())
            tool.unlink()
            return self.ask_for_tool(call)
        file = CONTROL / "llama-server.response"
        response = file.read_text() if file.exists() else "Vale."
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for word in response.split(" "):
            chunk = {
                "id": "fake",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "fake",
                "choices": [{"index": 0, "delta": {"content": word + " "}, "finish_reason": None}],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")

    def ask_for_tool(self, call: dict) -> None:
        # Like llama-server: the tool call in one delta and `finish_reason: tool_calls`.
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        delta = {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "fake-call",
                    "type": "function",
                    "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])},
                }
            ]
        }
        for choice in (
            {"index": 0, "delta": delta, "finish_reason": None},
            {"index": 0, "delta": {}, "finish_reason": "tool_calls"},
        ):
            chunk = {"id": "fake", "object": "chat.completion.chunk", "created": 0, "model": "fake", "choices": [choice]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")

    def speak(self, request: dict) -> None:
        # Like tts-server: the voice must be registered; `pcm` (the default) is a stream.
        write_down("speech", **{k: request.get(k) for k in ("input", "voice", "response_format")})
        if request.get("voice") not in VOICES:
            return self.respond(400, {"error": {"message": f"unknown voice '{request.get('voice')}'"}})
        if request.get("response_format", "pcm") != "pcm":
            return self.respond(400, {"error": {"message": "only pcm in the fake"}})
        self.send_response(200)
        self.send_header("Content-Type", "audio/pcm")
        self.end_headers()
        # A 600 Hz square wave: Opus would erase a constant (DC) tone.
        chunk = (struct.pack("<h", 1000) * 20 + struct.pack("<h", -1000) * 20) * 12  # 20 ms at 24 kHz
        for _ in range(5 * len(request["input"].split())):
            self.wfile.write(chunk)
            self.wfile.flush()

    def respond(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def on_sigterm(*_):
    write_down("sigterm")
    if not (CONTROL / f"{NAME}.ignores-sigterm").exists():
        sys.exit(0)


def main() -> int:
    write_down("start", argv=sys.argv, env=dict(os.environ))
    if missing := [f for f in REQUIRED[NAME] if flag(f) is None]:
        print(f"{NAME}: missing {missing}", file=sys.stderr)
        return 1
    signal.signal(signal.SIGTERM, on_sigterm)
    # llama-server listens from the start and answers 503 while loading; the
    # other two load the model before listening.
    while NAME != "llama-server" and loading():
        time.sleep(0.02)
    server = ThreadingHTTPServer((flag("--host", "127.0.0.1"), int(flag("--port", "8080"))), Handler)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
