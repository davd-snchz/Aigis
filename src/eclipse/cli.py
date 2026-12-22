"""CLI del backend. Su nombre sale del paquete."""

import argparse
import sys
from pathlib import Path

from eclipse import configuracion


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return args.orden(args)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=__package__)
    parser.add_argument(
        "--config",
        type=Path,
        default=configuracion.RUTA_POR_DEFECTO,
        help="ruta del fichero de configuración (por defecto: %(default)s)",
    )
    ordenes = parser.add_subparsers(required=True, metavar="orden")
    validar = ordenes.add_parser(
        "validar-config", help="valida la configuración sin arrancar nada"
    )
    validar.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    validar.set_defaults(orden=_validar_config)
    servir = ordenes.add_parser(
        "servir", help="arranca el backend (Dormido: lanza los modelos al conectar un dispositivo)"
    )
    servir.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    servir.set_defaults(orden=_servir)
    dormir = ordenes.add_parser(
        "dormir", help="descarga los modelos del backend en marcha aunque haya un dispositivo"
    )
    dormir.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    dormir.set_defaults(orden=_dormir)
    ptt = ordenes.add_parser(
        "ptt",
        help="tecla global de push-to-talk: pulsa o suelta en el Dispositivo activo",
    )
    ptt.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    ptt.add_argument("accion", choices=("press", "release"))
    ptt.set_defaults(orden=_ptt)
    tecla = ordenes.add_parser(
        "tecla-global",
        help="demonio que registra la tecla de push-to-talk con el portal XDG GlobalShortcuts",
    )
    tecla.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    tecla.set_defaults(orden=_tecla_global)
    return parser


def _cargar(ruta: Path) -> configuracion.Configuracion | None:
    try:
        return configuracion.cargar(ruta)
    except configuracion.ConfiguracionInvalida as error:
        print(f"Configuración no válida: {ruta}", file=sys.stderr)
        for linea in error.errores:
            print(f"  - {linea}", file=sys.stderr)
        return None


def _servir(args: argparse.Namespace) -> int:
    if (cfg := _cargar(args.config)) is None:
        return 1
    import uvicorn

    from eclipse.web import crear_app

    uvicorn.run(crear_app(cfg), host=cfg.web.host, port=cfg.web.puerto)
    return 0


def _dormir(args: argparse.Namespace) -> int:
    if (cfg := _cargar(args.config)) is None:
        return 1
    import httpx

    url = f"http://{cfg.web.host}:{cfg.web.puerto}/api/dormir"
    try:
        respuesta = httpx.post(url, timeout=30)
        respuesta.raise_for_status()
    except httpx.HTTPError as error:
        print(f"No se pudo dormir el backend en {url}: {error}", file=sys.stderr)
        return 1
    print("Dormido.")
    return 0


def _cargar_web(ruta: Path) -> configuracion.Web | None:
    try:
        return configuracion.cargar_web(ruta)
    except configuracion.ConfiguracionInvalida as error:
        print(f"Configuración no válida: {ruta}", file=sys.stderr)
        for linea in error.errores:
            print(f"  - {linea}", file=sys.stderr)
        return None


def _ptt(args: argparse.Namespace) -> int:
    """Para los binds del escritorio (sway, X11…): si el backend no está, solo queda el error."""
    from eclipse import tecla_global

    if (web := _cargar_web(args.config)) is None:
        return 1
    accion = tecla_global.pulsar if args.accion == "press" else tecla_global.soltar
    return 0 if accion(tecla_global.url_del_backend(web)) else 1


def _tecla_global(args: argparse.Namespace) -> int:
    import asyncio

    from eclipse import portal_atajos, tecla_global

    if (web := _cargar_web(args.config)) is None:
        return 1
    try:
        asyncio.run(portal_atajos.demonio(tecla_global.url_del_backend(web)))
    except portal_atajos.PortalNoDisponible as error:
        print(f"No se pudo registrar la tecla con el portal GlobalShortcuts: {error}", file=sys.stderr)
        print("En sway, otros wlroots y X11, usa un bind nativo que llame a `ptt`.", file=sys.stderr)
        return 1
    return 0


def _validar_config(args: argparse.Namespace) -> int:
    if _cargar(args.config) is None:
        return 1
    print(f"Configuración válida: {args.config}")
    return 0
