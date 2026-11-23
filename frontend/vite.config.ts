import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the React app is served by Vite and /api is proxied to the FastAPI server (python -m mrc.api).
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8000" } },
  build: { outDir: "dist", sourcemap: false },
});
