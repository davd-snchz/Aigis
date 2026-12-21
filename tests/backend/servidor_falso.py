"""Servidor de modelos falso: se instala como binario en la subsección `servidor`.

Imita lo que el backend ve de llama-server, parakeet-server y tts-server (qué
flags exige cada uno, sus health checks y el registro de voces), sin modelos.
El tipo se saca del nombre del binario. Junto a la instalación de prueba:

- `registro.jsonl`: cada servidor apunta su arranque (argv, entorno y pid), las
  voces que le registran y las señales que recibe;
- `control/<binario>.cargando`: mientras exista, el servidor está cargando el
  modelo (llama-server responde 503; los otros dos aún no escuchan);
- `control/<binario>.ignora-sigterm`: el servidor no termina con SIGTERM;
- `control/<binario>.cuelga`: mientras exista, el servidor sigue vivo pero no
  contesta a ninguna petición (como un servidor colgado).
"""

import json
import os
import signal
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
        if self.path == "/v1/audio/voices" and NOMBRE in CON_VOCES:
            voz = json.loads(cuerpo)
            apuntar("voz", voz=voz)
            return self.responder(200, {"name": voz["name"], "status": "registered"})
        self.responder(404, {"error": {"message": "File Not Found"}})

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
