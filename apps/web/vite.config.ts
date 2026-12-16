import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Fixed port: the desktop shell loads this URL in development (apps/desktop).
    port: 5173,
    strictPort: true,
    proxy: {
      // Same-origin API calls in development; the backend listens on 127.0.0.1:8000.
      "/api": "http://127.0.0.1:8000",
    },
  },
  build: {
    target: "es2022",
    // three.js (~900 kB minified) lives in its own chunk, loaded only when the 3D view opens.
    chunkSizeWarningLimit: 1000,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    // Page tests click through several screens; give a busy machine room before failing.
    testTimeout: 20000,
  },
});
