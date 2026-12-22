#!/usr/bin/env bash
# Instala la tecla global de push-to-talk en el host: el `.desktop` que pide el portal y la unidad
# de usuario de systemd que arranca `eclipse tecla-global` con la sesión gráfica.
# Se puede volver a ejecutar: sobrescribe los dos ficheros y reinicia la unidad.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
aplicaciones="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
unidades="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

cd "$repo"
uv sync --frozen --no-config

mkdir -p "$aplicaciones" "$unidades"
sed "s|/ruta/a/Aigis|$repo|g" despliegue/aigis.desktop > "$aplicaciones/aigis.desktop"
sed "s|/ruta/a/Aigis|$repo|g" despliegue/aigis-tecla-global.service > "$unidades/aigis-tecla-global.service"

systemctl --user daemon-reload
systemctl --user enable aigis-tecla-global.service
systemctl --user restart aigis-tecla-global.service

echo "Tecla global instalada. Logs: journalctl --user -u aigis-tecla-global -f"
echo "Falta asignarle una tecla en el escritorio (en Hyprland, un bind a aigis:push-to-talk)."
