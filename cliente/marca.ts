// La marca en el build: los tokens de `brand/tokens.json` pasan a variables CSS con
// Style Dictionary (como hace la web de my-space-base). El JSON es la única fuente de
// verdad: `src/estilos/tokens.css` se genera en cada arranque de Vite y no se versiona.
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
