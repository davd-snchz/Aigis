"""CLI del backend. Su nombre sale del paquete."""

import argparse
import sys
from pathlib import Path

from aigis import configuracion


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
    return parser


def _validar_config(args: argparse.Namespace) -> int:
    try:
        configuracion.cargar(args.config)
    except configuracion.ConfiguracionInvalida as error:
        print(f"Configuración no válida: {args.config}", file=sys.stderr)
        for linea in error.errores:
            print(f"  - {linea}", file=sys.stderr)
        return 1
    print(f"Configuración válida: {args.config}")
    return 0
