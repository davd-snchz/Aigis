"""The backend's CLI. Its name comes from the package."""

import argparse
import sys
from pathlib import Path

from eclipse import config


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return args.command(args)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=__package__)
    parser.add_argument(
        "--config",
        type=Path,
        default=config.DEFAULT_PATH,
        help="ruta del fichero de configuración (por defecto: %(default)s)",
    )
    commands = parser.add_subparsers(required=True, metavar="command")
    validate = commands.add_parser(
        "validar-config", help="valida la configuración sin arrancar nada"
    )
    validate.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    validate.set_defaults(command=_validate_config)
    serve = commands.add_parser(
        "servir", help="arranca el backend (Dormido: lanza los modelos al conectar un dispositivo)"
    )
    serve.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    serve.set_defaults(command=_serve)
    sleep = commands.add_parser(
        "dormir", help="descarga los modelos del backend en marcha aunque haya un dispositivo"
    )
    sleep.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    sleep.set_defaults(command=_sleep)
    ptt = commands.add_parser(
        "ptt",
        help="tecla global de push-to-talk: pulsa o suelta en el Dispositivo activo",
    )
    ptt.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    ptt.add_argument("action", choices=("press", "release"))
    ptt.set_defaults(command=_ptt)
    key = commands.add_parser(
        "tecla-global",
        help="demonio que registra la tecla de push-to-talk con el portal XDG GlobalShortcuts",
    )
    key.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    key.set_defaults(command=_global_key)
    return parser


def _load(path: Path) -> config.Config | None:
    try:
        return config.load(path)
    except config.InvalidConfig as error:
        print(f"Configuración no válida: {path}", file=sys.stderr)
        for line in error.errors:
            print(f"  - {line}", file=sys.stderr)
        return None


def _serve(args: argparse.Namespace) -> int:
    if (cfg := _load(args.config)) is None:
        return 1
    import uvicorn

    from eclipse.web import create_app

    uvicorn.run(create_app(cfg), host=cfg.web.host, port=cfg.web.port)
    return 0


def _sleep(args: argparse.Namespace) -> int:
    if (cfg := _load(args.config)) is None:
        return 1
    import httpx

    url = f"http://{cfg.web.host}:{cfg.web.port}/api/dormir"
    try:
        response = httpx.post(url, timeout=30)
        response.raise_for_status()
    except httpx.HTTPError as error:
        print(f"No se pudo dormir el backend en {url}: {error}", file=sys.stderr)
        return 1
    print("Dormido.")
    return 0


def _load_web(path: Path) -> config.Web | None:
    try:
        return config.load_web(path)
    except config.InvalidConfig as error:
        print(f"Configuración no válida: {path}", file=sys.stderr)
        for line in error.errors:
            print(f"  - {line}", file=sys.stderr)
        return None


def _ptt(args: argparse.Namespace) -> int:
    """For the desktop binds (sway, X11…): if the backend isn't there, only the error is left."""
    from eclipse import global_key

    if (web := _load_web(args.config)) is None:
        return 1
    action = global_key.press if args.action == "press" else global_key.release
    return 0 if action(global_key.backend_url(web)) else 1


def _global_key(args: argparse.Namespace) -> int:
    import asyncio

    from eclipse import global_key, shortcuts_portal

    if (web := _load_web(args.config)) is None:
        return 1
    try:
        asyncio.run(shortcuts_portal.daemon(global_key.backend_url(web)))
    except shortcuts_portal.PortalUnavailable as error:
        print(f"No se pudo registrar la tecla con el portal GlobalShortcuts: {error}", file=sys.stderr)
        print("En sway, otros wlroots y X11, usa un bind nativo que llame a `ptt`.", file=sys.stderr)
        return 1
    return 0


def _validate_config(args: argparse.Namespace) -> int:
    if _load(args.config) is None:
        return 1
    print(f"Configuración válida: {args.config}")
    return 0
