// The brand in the build: the tokens of `brand/tokens.json` become CSS variables with
// Style Dictionary (as the my-space-base website does). The JSON is the single source
// of truth: `src/styles/tokens.css` is generated on every Vite start and isn't versioned.
import { Resvg } from "@resvg/resvg-js";
import fs from "node:fs";
import path from "node:path";
import StyleDictionary from "style-dictionary";
import type { Plugin } from "vite";

export function brandTokens(brand: string, target: string): Plugin {
  const generate = async () => {
    const sd = new StyleDictionary({
      source: [path.join(brand, "tokens.json")],
      usesDtcg: true,
      log: { verbosity: "silent", warnings: "warn" },
      platforms: {
        css: {
          transformGroup: "css",
          buildPath: path.dirname(target) + "/",
          files: [
            {
              destination: path.basename(target),
              format: "css/variables",
              // Tokens without `$type` (e.g. mark.clear-space) are prose, not CSS values.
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
    name: "brand-tokens",
    async buildStart() {
      await generate();
    },
  };
}

/**
 * What makes the app installable, taken from the brand: the favicon, the PNG icons
 * (the mark on the tokens' ink) and the manifest. The backend serves the manifest
 * filling in the product name (`product_name`), so here it goes without a name.
 */
export function brandPwa(brand: string): Plugin {
  const files = () => {
    const tokens = JSON.parse(fs.readFileSync(path.join(brand, "tokens.json"), "utf8"));
    const ink: string = tokens.color.ink.$value;
    const read = (svg: string) => fs.readFileSync(path.join(brand, "assets", svg), "utf8");
    const icon = (side: number, fill: number) => png(onBackground(read("mark-eclipse-dark.svg"), ink, fill), side);
    const manifest = {
      name: "",
      lang: "es",
      start_url: "/",
      scope: "/",
      display: "standalone",
      background_color: ink,
      theme_color: ink,
      icons: [
        { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
        { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
        { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
      ],
    };
    return new Map<string, string | Uint8Array>([
      ["favicon.svg", read("mark-eclipse-small.svg")],
      ["icons/icon-192.png", icon(192, 1)],
      ["icons/icon-512.png", icon(512, 1)],
      // Masks crop down to an 80 % circle: the mark goes smaller.
      ["icons/icon-maskable-512.png", icon(512, 0.7)],
      ["icons/apple-touch-icon.png", icon(180, 1)],
      ["manifest.webmanifest", JSON.stringify(manifest, null, 2)],
    ]);
  };
  return {
    name: "brand-pwa",
    configureServer(server) {
      // In development, the backend gives the manifest through the proxy; the icons, here.
      const generated = files();
      generated.delete("manifest.webmanifest");
      server.middlewares.use((request, response, next) => {
        const file = generated.get((request.url ?? "").slice(1));
        if (file === undefined) return next();
        response.setHeader("Content-Type", request.url!.endsWith(".svg") ? "image/svg+xml" : "image/png");
        response.end(file);
      });
    },
    generateBundle() {
      for (const [fileName, source] of files()) {
        this.emitFile({ type: "asset", fileName, source });
      }
    },
  };
}

/** The mark (viewBox 64×64, with its clear space) centred on a square of `background`. */
function onBackground(mark: string, background: string, fill: number): string {
  const inside = mark.slice(mark.indexOf(">") + 1, mark.lastIndexOf("</svg>"));
  const side = 64 * fill;
  const margin = (64 - side) / 2;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
    <rect width="64" height="64" fill="${background}"/>
    <svg x="${margin}" y="${margin}" width="${side}" height="${side}" viewBox="0 0 64 64">${inside}</svg>
  </svg>`;
}

function png(svg: string, side: number): Uint8Array {
  return new Resvg(svg, { fitTo: { mode: "width", value: side } }).render().asPng();
}
