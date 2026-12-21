import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// En desarrollo, el servidor de Vite hace de proxy hacia el backend (`aigis servir`),
// así que la app ve la API en el mismo origen, igual que con el build servido por FastAPI.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
});
