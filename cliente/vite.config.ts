import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig, searchForWorkspaceRoot } from "vite";

import { pwaDeLaMarca, tokensDeLaMarca } from "./marca";

/** La marca: `brand/` de my-space-base, enlazada como submódulo fijado, sin copiarla. */
const MARCA = fileURLToPath(new URL("../vendor/my-space-base/brand", import.meta.url));

// En desarrollo, el servidor de Vite hace de proxy hacia el backend (`eclipse servir`),
// así que la app ve la API en el mismo origen, igual que con el build servido por FastAPI.
export default defineConfig({
  plugins: [
    react(),
    tokensDeLaMarca(MARCA, fileURLToPath(new URL("src/estilos/tokens.css", import.meta.url))),
    pwaDeLaMarca(MARCA),
  ],
  resolve: {
    alias: { "@marca": MARCA },
  },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/manifest.webmanifest": "http://127.0.0.1:8000",
    },
    // La marca queda fuera de la raíz de Vite; fijar `allow` sustituye el valor por defecto.
    fs: { allow: [searchForWorkspaceRoot(process.cwd()), MARCA] },
  },
});
