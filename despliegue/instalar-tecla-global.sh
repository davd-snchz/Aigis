#!/usr/bin/env bash
# Instala la tecla global de push-to-talk en el host: el `.desktop` que pide el portal y la unidad
# de usuario de systemd que arranca `eclipse tecla-global` con la sesión gráfica.
# Se puede volver a ejecutar: sobrescribe los dos ficheros y reinicia la unidad. Si quedan la
# unidad y el `.desktop` de cuando el producto se llamaba Aigis, los para y los borra.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
aplicaciones="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
unidades="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

cd "$repo"
uv sync --frozen --no-config

if [[ -e "$unidades/aigis-tecla-global.service" ]]; then
  systemctl --user disable --now aigis-tecla-global.service || true
  rm -f "$unidades/aigis-tecla-global.service"
fi
rm -f "$aplicaciones/aigis.desktop"

mkdir -p "$aplicaciones" "$unidades"
sed "s|/ruta/al/repo|$repo|g" despliegue/eclipse.desktop > "$aplicaciones/eclipse.desktop"
sed "s|/ruta/al/repo|$repo|g" despliegue/eclipse-tecla-global.service > "$unidades/eclipse-tecla-global.service"

systemctl --user daemon-reload
systemctl --user enable eclipse-tecla-global.service
systemctl --user restart eclipse-tecla-global.service

echo "Tecla global instalada. Logs: journalctl --user -u eclipse-tecla-global -f"
echo "Falta asignarle una tecla en el escritorio (en Hyprland, un bind a eclipse:push-to-talk)."
