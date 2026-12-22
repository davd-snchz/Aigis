# Eclipse

Asistente de voz local en español. Se llamó Aigis mientras se construía (nombre de trabajo); el repo conserva ese nombre.
La spec está en el issue #28 y el vocabulario en [`GLOSSARY.md`](GLOSSARY.md).

## Backend

Requiere [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run eclipse validar-config                 # valida config.toml sin arrancar nada
uv run eclipse --config otra.toml validar-config
uv run pytest                                 # tests, sin GPU
```

- La configuración vive en [`config.toml`](config.toml), en la raíz.
- Los secretos van solo en variables de entorno; ver [`.env.example`](.env.example).
  Por ejemplo: `uv run --env-file .env eclipse validar-config`.
- El Agente delegado `claude` usa la credencial de `[agente_delegado] credencial`, y solo le llega esa:
  - `"suscripcion"` (Pro/Max): `CLAUDE_CODE_OAUTH_TOKEN`. Se genera una vez con `claude setup-token`
    (abre el navegador para iniciar sesión e imprime un token que vale un año).
  - `"api_key"`: `ANTHROPIC_API_KEY`, de la Claude Console.

  `max_turns` y `max_budget_usd` valen en los dos modos; con la suscripción, el presupuesto es un tope de
  esfuerzo que protege el límite de uso. Si el límite se agota, la Delegación falla y se anuncia.
- `uv run eclipse servir` arranca el backend en `http://127.0.0.1:8000`, Dormido. Al conectar un dispositivo
  lanza los servidores de modelos de `config.toml` y los Despierta; `uv run eclipse dormir` los descarga.
- Cada alternativa de modelo es un único valor de `config.toml`: el `modelo` de `[llm.servidor]`
  (Qwen3.5-4B) o de `[tts.servidor]` (TTS 1.7B), o `dispositivo = "cpu"` en `[stt.servidor]`.
- El log lleva el desglose de latencia de Pipecat de cada Turno («Latencia del Turno»).

## Cliente

Requiere Node 22 o posterior. Las versiones de `@pipecat-ai/*` están fijadas a las que hablan el mismo
protocolo RTVI que la versión de Pipecat del backend: se suben juntas, en su propio commit.

Los estilos, las fuentes y los iconos salen de la marca, que no se copia: es el submódulo
`vendor/my-space-base`, fijado al commit que enlaza `docs/marca/README.md`. Si moviste el repo sin él:
`git submodule update --init`.

```bash
cd cliente
npm ci
npm run build   # el backend sirve cliente/dist en http://127.0.0.1:8000
npm run dev     # o Vite en http://localhost:5173, con /api hacia el backend
```

Al abrir la app se conecta (y Despierta al asistente si estaba Dormido). Mantén pulsado el panel del
eclipse (o el espacio) mientras hablas y suelta al terminar. T cambia entre el tema oscuro y el claro.

## Despliegue

Para tenerlo siempre en marcha y abrirlo desde cualquier dispositivo de la tailnet: `docker compose up -d`
y `tailscale serve`. Todo lo necesario está en [`despliegue/README.md`](despliegue/README.md).

## Tecla global de push-to-talk

Una tecla para hablar aunque la app no tenga el foco. Actúa siempre sobre el Dispositivo activo: al
pulsar, la voz se calla en él y empieza tu Turno; al soltar, termina. Sin Dispositivo activo no hace nada
(no Despierta al asistente). Si el backend no está, el fallo solo queda en el log.

El contrato son dos endpoints locales del backend, `POST /api/pulsar` y `POST /api/soltar`, envueltos en
`eclipse ptt press|release`. `ptt` solo lee `[web]` de `config.toml`: no necesita la credencial de Claude. En los
binds, usa la ruta absoluta del binario (`.venv/bin/eclipse` tras `uv sync`) y `--config` con la ruta absoluta.

### Hyprland, KDE y GNOME (48 o posterior): portal GlobalShortcuts

`eclipse tecla-global` es un demonio que registra el atajo `push-to-talk` con el portal XDG GlobalShortcuts
y reenvía `Activated` (pulsar) y `Deactivated` (soltar) al backend. El portal solo acepta la app si
existe su `.desktop` con un `Exec` que esté en disco, en `~/.local/share/applications/eclipse.desktop`:

```ini
[Desktop Entry]
Type=Application
Name=Eclipse
Comment=Tecla global de push-to-talk
Exec=/ruta/al/repo/.venv/bin/eclipse tecla-global
NoDisplay=true
```

En Hyprland, el portal no elige la tecla: se le asigna con un bind al atajo `eclipse:push-to-talk`
(`hyprctl globalshortcuts` lo lista mientras el demonio corre). El dispatcher `global` manda también el
soltar al levantar la tecla.

```lua
-- hyprland.lua
hl.bind("SUPER + F12", hl.dsp.global("eclipse:push-to-talk"))
```

```ini
# hyprland.conf (sintaxis anterior a Lua)
bind = SUPER, F12, global, eclipse:push-to-talk
```

En KDE y GNOME, el escritorio pregunta qué tecla usar la primera vez que el demonio registra el atajo.

### sway y otros compositores wlroots

No implementan el portal de atajos: el bind nativo llama a `ptt`. `--no-repeat` evita que la repetición
de teclado vuelva a pulsar mientras la mantienes. Un bind `--release` con modificador solo salta si sueltas
la tecla antes que el modificador; con una tecla sola (p. ej. `F13` o `Pause`) no hay que pensarlo.

```
# ~/.config/sway/config
bindsym --no-repeat Mod4+F12 exec /ruta/al/repo/.venv/bin/eclipse --config /ruta/a/config.toml ptt press
bindsym --release   Mod4+F12 exec /ruta/al/repo/.venv/bin/eclipse --config /ruta/a/config.toml ptt release
```

### X11

Con `sxhkd` (`@` es al soltar) o `xbindkeys` (`release +`). En X11 la repetición automática manda pares
soltar-pulsar mientras se mantiene la tecla, y cortaría el Turno: desactívala para esa tecla con
`xset -r <keycode>` (`xev` da el keycode; F12 suele ser 96).

```
# ~/.config/sxhkd/sxhkdrc
super + F12
    /ruta/al/repo/.venv/bin/eclipse --config /ruta/a/config.toml ptt press
super + @F12
    /ruta/al/repo/.venv/bin/eclipse --config /ruta/a/config.toml ptt release
```

```
# ~/.xbindkeysrc
"/ruta/al/repo/.venv/bin/eclipse --config /ruta/a/config.toml ptt press"
    Mod4 + F12
"/ruta/al/repo/.venv/bin/eclipse --config /ruta/a/config.toml ptt release"
    release + Mod4 + F12
```
