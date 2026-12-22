# Brand

David's personal brand isn't copied here: it lives in the `brand/` folder of the
[davd-snchz/my-space-base](https://github.com/davd-snchz/my-space-base/tree/5fe4bc906656eaa32cc33bc1129dad1d5b4aee65/brand)
repo, which is the source of truth. The [davdsanchz.es/brand](https://davdsanchz.es/brand) page
is generated from that folder (system v0.4, direction «D2 · Source × Eclipse, textured day»).

Link pinned to commit `5fe4bc9` (2026-12-16). The client uses it as a submodule
(`vendor/my-space-base`), pinned to the same commit. If the brand changes, move the
submodule and update the link in the same commit; don't copy files into this repo. Locally it is at `~/codes/my-space-base/brand/`.

## What is in each file

| File | Content | What it is for in Eclipse |
|---|---|---|
| `vision.md` | The myth (Moon = borrowed light, Sun = own light, eclipse), the audience, the visual direction, the texture («textured day») and the «Orbit» cursor motion. | The app and the Persona |
| `voice.md` | The tone: clean, elevated and with perspective. Vocabulary that is used and avoided, with examples. **It is written in English.** | The Persona |
| `tokens.json` | The design tokens: `color`, `role`, `font`, `space`, `radius`, `border`, `texture`, `motion`, `mark`. | The app (the CSS comes from here) |
| `specs.md` | Sizes and rules for each piece (avatar, banners, OG, favicon…). | The favicon and the PWA icons |
| `profiles.md` | The texts for LinkedIn, X, etc. | The rebranding to Eclipse |
| `assets/mark-eclipse-{light,dark,small}.svg` | The mark (the eclipse). `small` is for sizes of 24 px or less. | The app's icon |
| `templates/` | Scripts that generate the pieces as PNG. | The rebranding |

## The essentials, in short

- Palette: black `#0A0A0A`, white `#FFFFFF` and a single accent, eclipse red `#6B1F17`, only for details (3–5 %). Never red text on black.
- Typography: Geist (text), Instrument Serif in italics (one word or phrase per headline) and Geist Mono (metadata).
- Light mode by default. Black is reserved for the «cold» sections.
- The texture never touches the text.

The exact values are in `tokens.json`. This summary doesn't replace them.

## Explorations on claude.ai

The design artifacts «Own light: visual directions», «Cursor: three directions»
and «Section texture: alternatives to shards» were the exploration that led to v0.4.
What was decided in them is already in `brand/`, so they aren't archived here.
