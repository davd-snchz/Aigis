# Despliegue: Docker en el PC y `tailscale serve` en la tailnet

El backend corre en un contenedor (`compose.yaml` y `Dockerfile`, en la raíz) que arranca con el
demonio de Docker al encender el PC, sin sesión iniciada. Escucha en `127.0.0.1:8000`, y
`tailscale serve` lo publica por HTTPS solo dentro de la tailnet. Nada queda expuesto a internet.

La tecla global de push-to-talk no va en el contenedor. Corre en el host, dentro de la sesión
gráfica, como unidad de usuario de systemd (ver [Tecla global](#tecla-global-en-el-host)).

## Qué hay en el contenedor y qué viene del host

- **En la imagen:** el backend (Python 3.12 con uv y `uv.lock`, sin torch ni ROCm), el build del cliente,
  Vulkan con RADV y las bibliotecas que piden los servidores de modelos. La base es Arch porque los
  servidores están compilados en este Arch (piden `GLIBC_2.43`).
- **Montado del host, de solo lectura y en las mismas rutas:** los builds de `llama.cpp`,
  `parakeet.cpp` y `qwentts.cpp`, y `~/models`. Sus `RUNPATH` son absolutos, y así los `~/...` de
  `config.toml` valen igual dentro. También se montan `config.toml` y `persona/` del repo.
- **GPU:** `/dev/dri`. Los servidores usan `Vulkan0`, la dGPU, igual que en el host.
- **Red del host** (`network_mode: host`): el audio WebRTC va directo por la IP 100.x de la tailnet,
  por UDP en puertos efímeros y sin STUN ni TURN. Los servidores de modelos escuchan en
  `127.0.0.1:8081-8083`.
- **Secretos:** `.env` (`env_file`), solo al ejecutar, nunca en la imagen.
- **HOME del contenedor:** un tmpfs. Claude Code, el Agente delegado, guarda ahí su estado, que se pierde
  al reiniciar.

## Puesta en marcha

Requisitos: Docker con el plugin compose, el servicio `docker` habilitado (`systemctl is-enabled docker`)
y los binarios y modelos de `config.toml` ya en el host.

```bash
git submodule update --init           # la marca, que necesita el build del cliente
claude setup-token                    # con la suscripción: imprime el token
cp .env.example .env                  # y rellena CLAUDE_CODE_OAUTH_TOKEN (o ANTHROPIC_API_KEY)
docker compose up -d --build
curl -s http://127.0.0.1:8000/api/estado     # {"estado":"dormido",...}
```

Si tu usuario no es el 1000:1000, el grupo `render` no es el 987 o el grupo `systemd-journal` no es el
981, ajústalo en `.env` (ver `.env.example`). `id`, `getent group render` y
`getent group systemd-journal` te dan los números.

El Agente delegado lee el journal del host con `journalctl` (montado de solo lectura): «pídele a Claude
que revise los logs» funciona desde el contenedor. Cualquier otro comando de shell se le deniega.
También ve `~/codes` en solo lectura, para leer y revisar tus proyectos, y puede listar carpetas con
`ls`. Trabaja desde tu home, así que vale con «pídele a Claude que revise el supervisor de Eclipse en mi
carpeta de código». Lo que lea, código o logs, se envía a Anthropic.

Arranca Dormido. Al abrir la app se lanzan los tres servidores en la GPU. Tras 10 minutos sin
dispositivo, o con `uv run eclipse dormir` desde el host, se descargan.

## Publicarlo en la tailnet

El 443 ya lo usa otro `serve` de esta máquina, así que va en otro puerto HTTPS, por ejemplo el 8443:

```bash
tailscale serve --bg --https=8443 http://127.0.0.1:8000
tailscale serve status                # https://<máquina>.<tailnet>.ts.net:8443 (tailnet only)
```

La app queda en `https://<máquina>.<tailnet>.ts.net:8443`. En el propio PC vale `http://127.0.0.1:8000`.
`--bg` hace que la configuración persista tras reiniciar.

## Día a día

| Quiero… | Comando |
|---|---|
| Ver los logs (van a journald) | `journalctl -t eclipse -f` o `docker compose logs -f` |
| Aplicar un cambio de `config.toml` o de `persona/` | `docker compose restart` |
| Aplicar un cambio de `.env` (p. ej. un token nuevo) | `docker compose up -d` (recrea el contenedor; `restart` no relee `.env`) |
| Aplicar un cambio de código o del cliente | `docker compose up -d --build` |
| Pararlo (no vuelve a arrancar al reiniciar) | `docker compose stop`; para volver, `docker compose start` |
| Quitarlo | `docker compose down` |

- Si `config.toml` apunta a una ruta nueva fuera de los montajes, añádela a `volumes` en `compose.yaml`.
  Por ejemplo, el TTS 1.7B de `~/bench/tts/qwen/models`.
- Si recompilas los servidores en el host después de actualizar Arch y no arrancan en el contenedor,
  porque su glibc es más nueva que la de la imagen, actualiza la imagen con
  `docker compose build --pull && docker compose up -d`.
- Al parar, el backend descarga los modelos. Si muere de golpe, los servidores mueren con él
  (`PR_SET_PDEATHSIG`) y el contenedor se va con ellos. `init: true` pone tini como PID 1.

## Tecla global en el host

`eclipse tecla-global` habla con el portal XDG GlobalShortcuts por el D-Bus de la sesión gráfica, así que
corre en el host con el `.venv` del repo. Llama al backend en `127.0.0.1:8000`, que es el
contenedor. Se instala una sola vez:

```bash
despliegue/instalar-tecla-global.sh
```

El script prepara el `.venv`, copia el `.desktop` a `~/.local/share/applications` y la unidad a
`~/.config/systemd/user` con las rutas del repo, y la habilita y arranca. Se puede volver a ejecutar,
por ejemplo tras mover el repo. Si quedan la unidad y el `.desktop` de Aigis
(`aigis-tecla-global.service`, `aigis.desktop`), los para y los borra.

La unidad va con la sesión gráfica (`PartOf=graphical-session.target`) y se reinicia si falla.
Sus logs: `journalctl --user -u eclipse-tecla-global -f`.

En Hyprland, el portal no elige la tecla: se asigna con un bind en `~/.config/hypr/hyprland.lua`. Con
el demonio en marcha, `hyprctl globalshortcuts` lista el atajo `eclipse:push-to-talk`.

```lua
hl.bind("SUPER + F12", hl.dsp.global("eclipse:push-to-talk"))
```

Para otros escritorios, mira [«Tecla global de push-to-talk»](../README.md#tecla-global-de-push-to-talk)
en el README.

## Si venías de Aigis

El producto se llamaba Aigis mientras se construía. Para pasar una instalación antigua a Eclipse:

```bash
docker rm -f aigis                       # el contenedor viejo (el nuevo se llama eclipse)
docker compose up -d --build
docker image rm aigis:local              # opcional: la imagen vieja
despliegue/instalar-tecla-global.sh      # rehace el .venv y retira la unidad de Aigis
```

Después, en `~/.config/hypr/hyprland.lua`, cambia el bind de `aigis:push-to-talk` a
`eclipse:push-to-talk` (Hyprland lo recarga al guardar; si no, `hyprctl reload`). Los logs pasan a `journalctl -t eclipse -f` y
`journalctl --user -u eclipse-tecla-global -f`. Si tenías `AIGIS_UID` u otras `AIGIS_*` en `.env`,
renómbralas a `ECLIPSE_*`.
