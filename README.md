# Eclipse (formerly Aigis)

A local voice assistant in Spanish. It was called Aigis while it was being built (a working name); the repo keeps that name.
The spec is in issue #28 and the vocabulary in [`GLOSSARY.md`](GLOSSARY.md).

## Backend

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run eclipse validate-config                 # validates config.toml without starting anything
uv run eclipse --config other.toml validate-config
uv run pytest                                 # tests, no GPU
```

- The configuration lives in [`config.toml`](config.toml), at the root.
- Secrets go only in environment variables; see [`.env.example`](.env.example).
  For example: `uv run --env-file .env eclipse validate-config`.
- The `claude` Delegated agent uses the credential of `[delegated_agent] credential`, and only that one reaches it:
  - `"subscription"` (Pro/Max): `CLAUDE_CODE_OAUTH_TOKEN`. It is generated once with `claude setup-token`
    (it opens the browser to sign in and prints a token valid for a year).
  - `"api_key"`: `ANTHROPIC_API_KEY`, from the Claude Console.

  `max_turns` and `max_budget_usd` apply in both modes; with the subscription, the budget is an effort cap
  that protects the usage limit. If the limit runs out, the Delegation fails and is announced.
- `uv run eclipse serve` starts the backend on `http://127.0.0.1:8000`, Asleep. When a device connects it
  launches the model servers of `config.toml` and Wakes them; `uv run eclipse sleep` unloads them.
- Each model alternative is a single value in `config.toml`: the `model` of `[llm.server]`
  (Qwen3.5-4B) or of `[tts.server]` (TTS 1.7B), or `device = "cpu"` in `[stt.server]`.
- The log carries Pipecat's latency breakdown of each Turn («Latencia del Turno»).

## Client

Requires Node 22 or later. The `@pipecat-ai/*` versions are pinned to the ones that speak the same
RTVI protocol as the backend's Pipecat version: they are bumped together, in their own commit.

The styles, fonts and icons come from the brand, which isn't copied: it is the
`vendor/my-space-base` submodule, pinned to the commit `docs/brand/README.md` links. If you moved the repo
without it: `git submodule update --init`.

```bash
cd client
npm ci
npm run build   # the backend serves client/dist on http://127.0.0.1:8000
npm run dev     # or Vite on http://localhost:5173, with /api going to the backend
```

Opening the app connects it (and Wakes the assistant if it was Asleep). Hold the eclipse panel (or the
space bar) down while you speak and let go when you finish. T switches between the dark and the light theme.

## Deployment

To keep it always running and open it from any device on the tailnet: `docker compose up -d`
and `tailscale serve`. Everything needed is in [`deploy/README.md`](deploy/README.md).

## Push-to-talk global key

A key to speak even when the app doesn't have focus. It always acts on the Active device: on press,
the voice goes quiet there and your Turn starts; on release, it ends. Without an Active device it does
nothing (it doesn't Wake the assistant). If the backend isn't there, the failure only goes to the log.

The contract is two local backend endpoints, `POST /api/press` and `POST /api/release`, wrapped in
`eclipse ptt press|release`. `ptt` only reads `[web]` from `config.toml`: it doesn't need the Claude
credential. In the binds, use the binary's absolute path (`.venv/bin/eclipse` after `uv sync`) and
`--config` with the absolute path.

### Hyprland, KDE and GNOME (48 or later): the GlobalShortcuts portal

`eclipse global-key` is a daemon that registers the `push-to-talk` shortcut with the XDG GlobalShortcuts
portal and forwards `Activated` (press) and `Deactivated` (release) to the backend. The portal only
accepts the app if its `.desktop` exists with an `Exec` that is on disk, in
`~/.local/share/applications/eclipse.desktop` (`deploy/install-global-key.sh` installs it):

```ini
[Desktop Entry]
Type=Application
Name=Eclipse
Comment=Tecla global de push-to-talk
Exec=/path/to/repo/.venv/bin/eclipse global-key
NoDisplay=true
```

On Hyprland, the portal doesn't pick the key: it is assigned with a bind to the `eclipse:push-to-talk`
shortcut (`hyprctl globalshortcuts` lists it while the daemon runs). The `global` dispatcher also sends
the release when the key goes up.

```lua
-- hyprland.lua
hl.bind("SUPER + F12", hl.dsp.global("eclipse:push-to-talk"))
```

```ini
# hyprland.conf (syntax before Lua)
bind = SUPER, F12, global, eclipse:push-to-talk
```

On KDE and GNOME, the desktop asks which key to use the first time the daemon registers the shortcut.

### sway and other wlroots compositors

They don't implement the shortcuts portal: the native bind calls `ptt`. `--no-repeat` keeps keyboard
repeat from pressing again while you hold it. A `--release` bind with a modifier only fires if you
release the key before the modifier; with a lone key (e.g. `F13` or `Pause`) there is nothing to think about.

```
# ~/.config/sway/config
bindsym --no-repeat Mod4+F12 exec /path/to/repo/.venv/bin/eclipse --config /path/to/config.toml ptt press
bindsym --release   Mod4+F12 exec /path/to/repo/.venv/bin/eclipse --config /path/to/config.toml ptt release
```

### X11

With `sxhkd` (`@` is on release) or `xbindkeys` (`release +`). On X11, auto-repeat sends
release-press pairs while the key is held, and it would cut the Turn: turn it off for that key with
`xset -r <keycode>` (`xev` gives the keycode; F12 is usually 96).

```
# ~/.config/sxhkd/sxhkdrc
super + F12
    /path/to/repo/.venv/bin/eclipse --config /path/to/config.toml ptt press
super + @F12
    /path/to/repo/.venv/bin/eclipse --config /path/to/config.toml ptt release
```

```
# ~/.xbindkeysrc
"/path/to/repo/.venv/bin/eclipse --config /path/to/config.toml ptt press"
    Mod4 + F12
"/path/to/repo/.venv/bin/eclipse --config /path/to/config.toml ptt release"
    release + Mod4 + F12
```

## License

Copyright (c) 2026 David Sánchez Palomino.

Eclipse is free software, licensed under the GNU Affero General Public License, version 3 or (at your
option) any later version (`AGPL-3.0-or-later`); the full text is in [`LICENSE`](LICENSE). It covers
everything in this repo, `persona/` included: the reference voice is synthetic, made with Qwen3-TTS
VoiceDesign (Apache-2.0), and the prompt is original text.

Whoever uses the app over the network can get its source (AGPL-3.0 §13): the app shows a «código fuente»
link to `source_url` in `config.toml`. If you run a modified version, point it at your source.

## Third-party

The license covers only Eclipse's own code. Dependencies, models and the contents of the Docker image keep
their own licenses. Among them:

- The Claude Code CLI, bundled by `claude-agent-sdk`, is proprietary. Eclipse runs it as a separate program
  and doesn't link it.
- Some wheels bundle FFmpeg, x264 and num2words, under the GPL or the LGPL.

The Docker image is built locally and isn't distributed.
