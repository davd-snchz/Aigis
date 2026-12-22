# Marca

La marca personal de David no se copia aquí: vive en la carpeta `brand/` del repo
[davd-snchz/my-space-base](https://github.com/davd-snchz/my-space-base/tree/5fe4bc906656eaa32cc33bc1129dad1d5b4aee65/brand),
que es la fuente de verdad. La página [davdsanchz.es/brand](https://davdsanchz.es/brand)
se genera desde esa carpeta (sistema v0.4, dirección «D2 · Source × Eclipse, textured day»).

Enlace fijado al commit `5fe4bc9` (2026-12-16). El cliente la usa como submódulo
(`vendor/my-space-base`), fijado al mismo commit. Si la marca cambia, mueve el
submódulo y actualiza el enlace en el mismo commit; no copies ficheros a este repo. En local está en `~/codes/my-space-base/brand/`.

## Qué hay en cada fichero

| Fichero | Contenido | Para qué sirve en Eclipse |
|---|---|---|
| `vision.md` | El mito (Luna = luz prestada, Sol = luz propia, eclipse), la audiencia, la dirección visual, la textura («textured day») y el movimiento del cursor «Orbit». | La app y la Persona |
| `voice.md` | El tono: limpio, elevado y con perspectiva. Vocabulario que se usa y que se evita, con ejemplos. **Está escrito en inglés.** | La Persona |
| `tokens.json` | Los tokens de diseño: `color`, `role`, `font`, `space`, `radius`, `border`, `texture`, `motion`, `mark`. | La app (el CSS sale de aquí) |
| `specs.md` | Tamaños y reglas de cada pieza (avatar, banners, OG, favicon…). | El favicon y los iconos de la PWA |
| `profiles.md` | Los textos de LinkedIn, X, etc. | El rebranding a Eclipse |
| `assets/mark-eclipse-{light,dark,small}.svg` | La marca (el eclipse). `small` es para tamaños de 24 px o menos. | El icono de la app |
| `templates/` | Scripts que generan las piezas en PNG. | El rebranding |

## Lo esencial, en resumen

- Paleta: negro `#0A0A0A`, blanco `#FFFFFF` y un único acento, el rojo eclipse `#6B1F17`, solo para detalles (3–5 %). Nunca texto rojo sobre negro.
- Tipografía: Geist (texto), Instrument Serif en cursiva (una palabra o frase por titular) y Geist Mono (metadatos).
- Modo claro por defecto. El negro se reserva para las secciones «frías».
- La textura nunca toca el texto.

Los valores exactos están en `tokens.json`. Este resumen no los sustituye.

## Exploraciones en claude.ai

Los artefactos de diseño «Own light: visual directions», «Cursor: three directions»
y «Section texture: alternatives to shards» fueron la exploración que llevó a la v0.4.
Lo que se decidió en ellos ya está en `brand/`, así que no se archivan aquí.
