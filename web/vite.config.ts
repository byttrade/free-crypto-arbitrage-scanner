import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const dir = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  plugins: [react()],
  root: dir,
  build: {
    outDir: path.join(dir, "..", "arbdesk", "web"),
    emptyOutDir: true,
    // lab.html — лаборатория конструктора (B6): та же страница в вебе и в окне (QtWebEngine)
    // sw — service worker PWA (G6): лежит в корне (/sw.js), чтобы его область была весь сайт
    rollupOptions: {
      // lab.html — только в Pro: в публичной сборке файла нет
      input: { main: path.join(dir, "index.html"), ...(fs.existsSync(path.join(dir, "lab.html")) ? { lab: path.join(dir, "lab.html") } : {}),
        sw: path.join(dir, "src", "sw.ts") },
      output: { entryFileNames: (c) => (c.name === "sw" ? "sw.js" : "assets/[name]-[hash].js") },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8780",
      "/ws": { target: "ws://127.0.0.1:8780", ws: true },
    },
  },
});
