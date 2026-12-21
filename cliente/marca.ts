// La marca en el build: los tokens de `brand/tokens.json` pasan a variables CSS con
// Style Dictionary (como hace la web de my-space-base). El JSON es la única fuente de
// verdad: `src/estilos/tokens.css` se genera en cada arranque de Vite y no se versiona.
import { Resvg } from "@resvg/resvg-js";
import fs from "node:fs";
import path from "node:path";
import StyleDictionary from "style-dictionary";
import type { Plugin } from "vite";

export function tokensDeLaMarca(marca: string, destino: string): Plugin {
  const generar = async () => {
    const sd = new StyleDictionary({
      source: [path.join(marca, "tokens.json")],
      usesDtcg: true,
      log: { verbosity: "silent", warnings: "warn" },
      platforms: {
        css: {
          transformGroup: "css",
          buildPath: path.dirname(destino) + "/",
          files: [
            {
              destination: path.basename(destino),
              format: "css/variables",
              // Los tokens sin `$type` (p. ej. mark.clear-space) son prosa, no valores CSS.
              filter: (token) => Boolean(token.$type),
              options: { outputReferences: true },
            },
          ],
        },
      },
    });
    await sd.buildAllPlatforms();
  };
  return {
    name: "tokens-de-la-marca",
    async buildStart() {
      await generar();
    },
  };
}

/**
 * Lo que hace instalable la app, sacado de la marca: el favicon, los iconos PNG
 * (la marca sobre la tinta de los tokens) y el manifest. El backend sirve el manifest
 * poniéndole el nombre del producto (`nombre_producto`), así que aquí va sin nombre.
 */
export function pwaDeLaMarca(marca: string): Plugin {
  const ficheros = () => {
    const tokens = JSON.parse(fs.readFileSync(path.join(marca, "tokens.json"), "utf8"));
    const tinta: string = tokens.color.ink.$value;
    const leer = (svg: string) => fs.readFileSync(path.join(marca, "assets", svg), "utf8");
    const icono = (lado: number, ocupa: number) =>
      png(conFondo(leer("mark-eclipse-dark.svg"), tinta, ocupa), lado);
    const manifest = {
      name: "",
      lang: "es",
      start_url: "/",
      scope: "/",
      display: "standalone",
      background_color: tinta,
      theme_color: tinta,
      icons: [
        { src: "/iconos/icono-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
        { src: "/iconos/icono-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
        { src: "/iconos/icono-mascara-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
      ],
    };
    return new Map<string, string | Uint8Array>([
      ["favicon.svg", leer("mark-eclipse-small.svg")],
      ["iconos/icono-192.png", icono(192, 1)],
      ["iconos/icono-512.png", icono(512, 1)],
      // Las máscaras recortan hasta un círculo del 80 %: la marca va más pequeña.
      ["iconos/icono-mascara-512.png", icono(512, 0.7)],
      ["iconos/apple-touch-icon.png", icono(180, 1)],
      ["manifest.webmanifest", JSON.stringify(manifest, null, 2)],
    ]);
  };
  return {
    name: "pwa-de-la-marca",
    configureServer(servidor) {
      // En desarrollo, el manifest lo da el backend por el proxy; los iconos, aquí.
      const generados = ficheros();
      generados.delete("manifest.webmanifest");
      servidor.middlewares.use((peticion, respuesta, siguiente) => {
        const fichero = generados.get((peticion.url ?? "").slice(1));
        if (fichero === undefined) return siguiente();
        respuesta.setHeader("Content-Type", peticion.url!.endsWith(".svg") ? "image/svg+xml" : "image/png");
        respuesta.end(fichero);
      });
    },
    generateBundle() {
      for (const [fileName, source] of ficheros()) {
        this.emitFile({ type: "asset", fileName, source });
      }
    },
  };
}

/** La marca (viewBox 64×64, con su espacio libre) centrada sobre un cuadrado de `fondo`. */
function conFondo(marca: string, fondo: string, ocupa: number): string {
  const dentro = marca.slice(marca.indexOf(">") + 1, marca.lastIndexOf("</svg>"));
  const lado = 64 * ocupa;
  const margen = (64 - lado) / 2;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
    <rect width="64" height="64" fill="${fondo}"/>
    <svg x="${margen}" y="${margen}" width="${lado}" height="${lado}" viewBox="0 0 64 64">${dentro}</svg>
  </svg>`;
}

function png(svg: string, lado: number): Uint8Array {
  return new Resvg(svg, { fitTo: { mode: "width", value: lado } }).render().asPng();
}
