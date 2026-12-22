#!/usr/bin/env bash
# Installs the push-to-talk global key on the host: the `.desktop` the portal asks for and the
# systemd user unit that starts `eclipse global-key` with the graphical session.
# It can be run again: it overwrites both files and restarts the unit. It stops and removes the
# units left from earlier names (`eclipse-tecla-global.service`, and Aigis's unit and `.desktop`).
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
applications="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
unit="eclipse-global-key.service"

cd "$repo"
uv sync --frozen --no-config

for old in eclipse-tecla-global.service aigis-tecla-global.service; do
  if [[ -e "$units/$old" ]]; then
    systemctl --user disable --now "$old" || true
    rm -f "$units/$old"
  fi
done
rm -f "$applications/aigis.desktop"

mkdir -p "$applications" "$units"
sed "s|/path/to/repo|$repo|g" deploy/eclipse.desktop > "$applications/eclipse.desktop"
sed "s|/path/to/repo|$repo|g" "deploy/$unit" > "$units/$unit"

systemctl --user daemon-reload
systemctl --user enable "$unit"
systemctl --user restart "$unit"

echo "Tecla global instalada. Logs: journalctl --user -u eclipse-global-key -f"
echo "Falta asignarle una tecla en el escritorio (en Hyprland, un bind a eclipse:push-to-talk)."
