# Deployment: Docker on the PC and `tailscale serve` on the tailnet

The backend runs in a container (`compose.yaml` and `Dockerfile`, at the root) that starts with the
Docker daemon when the PC boots, with no session logged in. It listens on `127.0.0.1:8000`, and
`tailscale serve` publishes it over HTTPS only inside the tailnet. Nothing is exposed to the internet.

The push-to-talk global key doesn't go in the container. It runs on the host, inside the graphical
session, as a systemd user unit (see [Global key](#global-key-on-the-host)).

## What is in the container and what comes from the host

- **In the image:** the backend (Python 3.12 with uv and `uv.lock`, without torch or ROCm), the client build,
  Vulkan with RADV and the libraries the model servers ask for. The base is Arch because the
  servers are built on this Arch (they ask for `GLIBC_2.43`).
- **Mounted from the host, read-only and at the same paths:** the `llama.cpp`, `parakeet.cpp` and
  `qwentts.cpp` builds, and `~/models`. Their `RUNPATH`s are absolute, and that way the `~/...` of
  `config.toml` hold inside too. The repo's `config.toml` and `persona/` are mounted as well.
- **GPU:** `/dev/dri`. The servers use `Vulkan0`, the dGPU, as on the host.
- **Host network** (`network_mode: host`): the WebRTC audio goes straight over the tailnet's 100.x IP,
  over UDP on ephemeral ports and without STUN or TURN. The model servers listen on
  `127.0.0.1:8081-8083`.
- **Secrets:** `.env` (`env_file`), only at runtime, never in the image.
- **The container's HOME:** a tmpfs. Claude Code, the Delegated agent, keeps its state there, which is lost
  on restart.

## Getting started

Requirements: Docker with the compose plugin, the `docker` service enabled (`systemctl is-enabled docker`)
and the binaries and models of `config.toml` already on the host.

```bash
git submodule update --init           # the brand, which the client build needs
claude setup-token                    # with the subscription: prints the token
cp .env.example .env                  # and fill in CLAUDE_CODE_OAUTH_TOKEN (or ANTHROPIC_API_KEY)
docker compose up -d --build
curl -s http://127.0.0.1:8000/api/state     # {"state":"asleep",...}
```

If your user isn't 1000:1000, the `render` group isn't 987 or the `systemd-journal` group isn't
981, set them in `.env` (see `.env.example`). `id`, `getent group render` and
`getent group systemd-journal` give you the numbers.

The Delegated agent reads the host's journal with `journalctl` (mounted read-only): «pídele a Claude
que revise los logs» works from the container. Any other shell command is denied to it.
It also sees `~/codes` read-only, to read and review your projects, and it can list folders with
`ls`. It works from your home, so «pídele a Claude que revise el supervisor de Eclipse en mi
carpeta de código» is enough. Whatever it reads, code or logs, is sent to Anthropic.

It starts Asleep. Opening the app launches the three servers on the GPU. After 10 minutes without a
device, or with `uv run eclipse sleep` from the host, they are unloaded.

## Publishing it on the tailnet

Port 443 is already used by another `serve` on this machine, so it goes on another HTTPS port, for example 8443:

```bash
tailscale serve --bg --https=8443 http://127.0.0.1:8000
tailscale serve status                # https://<machine>.<tailnet>.ts.net:8443 (tailnet only)
```

The app is at `https://<machine>.<tailnet>.ts.net:8443`. On the PC itself, `http://127.0.0.1:8000` works.
`--bg` makes the configuration persist across reboots.

## Day to day

| I want to… | Command |
|---|---|
| See the logs (they go to journald) | `journalctl -t eclipse -f` or `docker compose logs -f` |
| Apply a change to `config.toml` or `persona/` | `docker compose restart` |
| Apply a change to `.env` (e.g. a new token) | `docker compose up -d` (recreates the container; `restart` doesn't reread `.env`) |
| Apply a change to the code or the client | `docker compose up -d --build` |
| Stop it (it doesn't start again on reboot) | `docker compose stop`; to come back, `docker compose start` |
| Remove it | `docker compose down` |

- If `config.toml` points at a new path outside the mounts, add it to `volumes` in `compose.yaml`.
  For example, the 1.7B TTS in `~/bench/tts/qwen/models`.
- If you rebuild the servers on the host after updating Arch and they don't start in the container,
  because their glibc is newer than the image's, update the image with
  `docker compose build --pull && docker compose up -d`.
- On stop, the backend unloads the models. If it dies abruptly, the servers die with it
  (`PR_SET_PDEATHSIG`) and the container goes with them. `init: true` makes tini PID 1.

## Global key on the host

`eclipse global-key` talks to the XDG GlobalShortcuts portal over the graphical session's D-Bus, so
it runs on the host with the repo's `.venv`. It calls the backend on `127.0.0.1:8000`, which is the
container. It is installed once:

```bash
deploy/install-global-key.sh
```

The script prepares the `.venv`, copies the `.desktop` to `~/.local/share/applications` and the
`eclipse-global-key.service` unit to `~/.config/systemd/user` with the repo's paths, and enables and
starts it. It can be run again, for example after moving the repo. If units from earlier names are
left (`eclipse-tecla-global.service`, or Aigis's `aigis-tecla-global.service` and `aigis.desktop`),
it stops and removes them.

The unit goes with the graphical session (`PartOf=graphical-session.target`) and restarts if it fails.
Its logs: `journalctl --user -u eclipse-global-key -f`.

On Hyprland, the portal doesn't pick the key: it is assigned with a bind in `~/.config/hypr/hyprland.lua`.
With the daemon running, `hyprctl globalshortcuts` lists the `eclipse:push-to-talk` shortcut.

```lua
hl.bind("SUPER + F12", hl.dsp.global("eclipse:push-to-talk"))
```

For other desktops, see [«Push-to-talk global key»](../README.md#push-to-talk-global-key)
in the README.

## Coming from `eclipse-tecla-global`

The global key's unit used to be called `eclipse-tecla-global.service`. Rerun the script and it
replaces it with `eclipse-global-key.service`:

```bash
deploy/install-global-key.sh
```

The portal app id (`eclipse`) and the shortcut (`eclipse:push-to-talk`) don't change, so the
Hyprland bind stays as it is. The logs move to `journalctl --user -u eclipse-global-key -f`.

## Coming from Aigis

The product was called Aigis while it was being built. To move an old installation to Eclipse:

```bash
docker rm -f aigis                       # the old container (the new one is called eclipse)
docker compose up -d --build
docker image rm aigis:local              # optional: the old image
deploy/install-global-key.sh             # rebuilds the .venv and removes Aigis's unit
```

Then, in `~/.config/hypr/hyprland.lua`, change the bind from `aigis:push-to-talk` to
`eclipse:push-to-talk` (Hyprland reloads it on save; otherwise, `hyprctl reload`). The logs move to
`journalctl -t eclipse -f` and `journalctl --user -u eclipse-global-key -f`. If you had `AIGIS_UID` or
other `AIGIS_*` in `.env`, rename them to `ECLIPSE_*`.
