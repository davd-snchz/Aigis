"""Servidor de modelos falso: se instala como binario en la subsección `servidor`.

Imita lo que el backend ve de llama-server, parakeet-server y tts-server (qué
flags exige cada uno, sus health checks y el registro de voces), sin modelos.
El tipo se saca del nombre del binario. Junto a la instalación de prueba:

- `registro.jsonl`: cada servidor apunta su arranque (argv, entorno y pid), las
  voces que le registran y las señales que recibe;
- `control/<binario>.cargando`: mientras exista, el servidor está cargando el
  modelo (llama-server responde 503; los otros dos aún no escuchan);
- `control/<binario>.ignora-sigterm`: el servidor no termina con SIGTERM;
- `control/parakeet-server.texto`: lo que transcribe parakeet-server (si no, nada);
- `control/llama-server.respuesta`: lo que responde llama-server (si no, «Vale.»);
- `control/llama-server.tool`: una tool call (`{"name", "arguments"}` en JSON) que
  llama-server pide en vez de responder, una sola vez (se borra al usarla);
- `control/<binario>.cuelga`: mientras exista, el servidor sigue vivo pero no
  contesta a ninguna petición (como un servidor colgado).

tts-server responde en PCM s16le a 24 kHz con un tono, no silencio,
para que el test distinga su audio del de relleno.
"""

import json
import os
import signal
import struct
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BINARIO = Path(sys.argv[0])
NOMBRE = BINARIO.name
RAIZ = BINARIO.resolve().parent.parent
CONTROL = RAIZ / "control"
REGISTRO = RAIZ / "registro.jsonl"

# Flags obligatorios de cada servidor real (ver su `--help`).
OBLIGATORIOS = {
    "llama-server": ["-m"],
    "parakeet-server": ["--model"],
    "tts-server": ["--model", "--codec"],
}
# parakeet-server solo tiene `/health`; los otros dos también `/v1/models`.
CON_MODELOS = {"llama-server", "tts-server"}
CON_VOCES = {"tts-server"}
VOCES: set[str] = set()
"""Voces registradas en tts-server: como en el real, viven solo en su memoria."""


def apuntar(evento: str, **datos) -> None:
    linea = json.dumps({"servidor": NOMBRE, "evento": evento, "pid": os.getpid(), **datos})
    with REGISTRO.open("a") as registro:
        registro.write(linea + "\n")


def flag(nombre: str, por_defecto: str | None = None) -> str | None:
    argv = sys.argv[1:]
    return argv[argv.index(nombre) + 1] if nombre in argv else por_defecto


def cargando() -> bool:
    return (CONTROL / f"{NOMBRE}.cargando").exists()


def colgarse_si_toca() -> None:
    while (CONTROL / f"{NOMBRE}.cuelga").exists():
        time.sleep(0.02)


class Manejador(BaseHTTPRequestHandler):
    def do_GET(self):
        colgarse_si_toca()
        if cargando():
            return self.responder(503, {"error": {"message": "Loading model", "code": 503}})
        if self.path == "/health":
            return self.responder(200, {"status": "ok"})
        if self.path == "/v1/models" and NOMBRE in CON_MODELOS:
            return self.responder(200, {"object": "list", "data": [{"id": NOMBRE}]})
        self.responder(404, {"error": {"message": "File Not Found"}})

    def do_POST(self):
        colgarse_si_toca()
        cuerpo = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/v1/audio/transcriptions" and NOMBRE == "parakeet-server":
            return self.transcribir(cuerpo)
        if self.path == "/v1/chat/completions" and NOMBRE == "llama-server":
            return self.conversar(json.loads(cuerpo))
        if self.path == "/v1/audio/speech" and NOMBRE == "tts-server":
            return self.hablar(json.loads(cuerpo))
        if self.path == "/v1/audio/voices" and NOMBRE in CON_VOCES:
            voz = json.loads(cuerpo)
            apuntar("voz", voz=voz)
            VOCES.add(voz["name"])
            return self.responder(200, {"name": voz["name"], "status": "registered"})
        self.responder(404, {"error": {"message": "File Not Found"}})

    def transcribir(self, cuerpo: bytes) -> None:
        # Como parakeet-server: un multipart con el campo `file`, solo WAV.
        if b'name="file"' not in cuerpo:
            return self.responder(400, {"error": {"message": "missing required field 'file'"}})
        if b"RIFF" not in cuerpo or b"WAVE" not in cuerpo:
            return self.responder(400, {"error": {"message": "could not decode audio"}})
        apuntar("transcripcion", formato="wav")
        texto = CONTROL / "parakeet-server.texto"
        self.responder(200, {"text": texto.read_text() if texto.exists() else ""})

    def conversar(self, peticion: dict) -> None:
        # Como llama-server con `stream: true`: eventos SSE con deltas y `[DONE]`.
        apuntar(
            "chat",
            messages=peticion["messages"],
            stream=peticion.get("stream", False),
            max_tokens=peticion.get("max_tokens", peticion.get("max_completion_tokens")),
        )
        tool = CONTROL / "llama-server.tool"
        if tool.exists():
            llamada = json.loads(tool.read_text())
            tool.unlink()
            return self.pedir_tool(llamada)
        fichero = CONTROL / "llama-server.respuesta"
        respuesta = fichero.read_text() if fichero.exists() else "Vale."
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for palabra in respuesta.split(" "):
            trozo = {
                "id": "falso",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "falso",
                "choices": [{"index": 0, "delta": {"content": palabra + " "}, "finish_reason": None}],
            }
            self.wfile.write(f"data: {json.dumps(trozo)}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")

    def pedir_tool(self, llamada: dict) -> None:
        # Como llama-server: la tool call en un delta y `finish_reason: tool_calls`.
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        delta = {
            "tool_calls": [
                {
                    "index": 0,
                    "id": "llamada-falsa",
                    "type": "function",
                    "function": {"name": llamada["name"], "arguments": json.dumps(llamada["arguments"])},
                }
            ]
        }
        for eleccion in (
            {"index": 0, "delta": delta, "finish_reason": None},
            {"index": 0, "delta": {}, "finish_reason": "tool_calls"},
        ):
            trozo = {"id": "falso", "object": "chat.completion.chunk", "created": 0, "model": "falso", "choices": [eleccion]}
            self.wfile.write(f"data: {json.dumps(trozo)}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")

    def hablar(self, peticion: dict) -> None:
        # Como tts-server: la voz debe estar registrada; `pcm` (por defecto) es un stream.
        apuntar("habla", **{k: peticion.get(k) for k in ("input", "voice", "response_format")})
        if peticion.get("voice") not in VOCES:
            return self.responder(400, {"error": {"message": f"unknown voice '{peticion.get('voice')}'"}})
        if peticion.get("response_format", "pcm") != "pcm":
            return self.responder(400, {"error": {"message": "solo pcm en el falso"}})
        self.send_response(200)
        self.send_header("Content-Type", "audio/pcm")
        self.end_headers()
        # Onda cuadrada de 600 Hz: un tono constante (continua) lo borraría Opus.
        trozo = (struct.pack("<h", 1000) * 20 + struct.pack("<h", -1000) * 20) * 12  # 20 ms a 24 kHz
        for _ in range(5 * len(peticion["input"].split())):
            self.wfile.write(trozo)
            self.wfile.flush()

    def responder(self, codigo: int, cuerpo: dict) -> None:
        datos = json.dumps(cuerpo).encode()
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def log_message(self, *args):
        pass


def al_recibir_sigterm(*_):
    apuntar("sigterm")
    if not (CONTROL / f"{NOMBRE}.ignora-sigterm").exists():
        sys.exit(0)


def main() -> int:
    apuntar("arranque", argv=sys.argv, entorno=dict(os.environ))
    if faltan := [f for f in OBLIGATORIOS[NOMBRE] if flag(f) is None]:
        print(f"{NOMBRE}: faltan {faltan}", file=sys.stderr)
        return 1
    signal.signal(signal.SIGTERM, al_recibir_sigterm)
    # llama-server escucha desde el principio y da 503 mientras carga; los otros
    # dos cargan el modelo antes de escuchar.
    while NOMBRE != "llama-server" and cargando():
        time.sleep(0.02)
    servidor = ThreadingHTTPServer((flag("--host", "127.0.0.1"), int(flag("--port", "8080"))), Manejador)
    servidor.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
