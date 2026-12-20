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
