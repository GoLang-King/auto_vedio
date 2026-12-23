import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  base: "/app/",
  build: {
    outDir: "../src/storyvision/api/static/dist",
    emptyOutDir: true,
    sourcemap: false,
  },
  // @ts-expect-error vitest config extension
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test/setup.ts",
  },
});
