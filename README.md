# Aigis

Asistente de voz local en español. Nombre de trabajo: el producto pasará a llamarse Eclipse.
La spec está en el issue #28 y el vocabulario en [`GLOSSARY.md`](GLOSSARY.md).

## Backend

Requiere [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run aigis validar-config                   # valida config.toml sin arrancar nada
uv run aigis --config otra.toml validar-config
uv run pytest                                 # tests, sin GPU
```

- La configuración vive en [`config.toml`](config.toml), en la raíz.
- Los secretos (`ANTHROPIC_API_KEY`) van solo en variables de entorno; ver [`.env.example`](.env.example).
  Por ejemplo: `uv run --env-file .env aigis validar-config`.
- `uv run aigis servir` arranca el backend en `http://127.0.0.1:8000`, Dormido. Al conectar un dispositivo
  lanza los servidores de modelos de `config.toml` y los Despierta; `uv run aigis dormir` los descarga.
- Cada alternativa de modelo es un único valor de `config.toml`: el `modelo` de `[llm.servidor]`
  (Qwen3.5-4B) o de `[tts.servidor]` (TTS 1.7B), o `dispositivo = "cpu"` en `[stt.servidor]`.
- El log lleva el desglose de latencia de Pipecat de cada Turno («Latencia del Turno»).

## Cliente

Requiere Node 22 o posterior. Las versiones de `@pipecat-ai/*` están fijadas a las que hablan el mismo
protocolo RTVI que la versión de Pipecat del backend: se suben juntas, en su propio commit.

```bash
cd cliente
npm ci
npm run build   # el backend sirve cliente/dist en http://127.0.0.1:8000
npm run dev     # o Vite en http://localhost:5173, con /api hacia el backend
```

Mantén pulsado el botón (o el espacio) mientras hablas y suelta al terminar.
