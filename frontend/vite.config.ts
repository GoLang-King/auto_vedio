import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  base: "/",
  build: {
    outDir: "../src/storyvision/api/static/dist",
    emptyOutDir: true,
    sourcemap: false,
  },
  // @ts-expect-error vitest config extension
  test: {
    environment: "jsdom",
    environmentOptions: { jsdom: { url: "http://localhost:8767/" } },
    globals: true,
    setupFiles: "./src/test/setup.ts",
  },
});
