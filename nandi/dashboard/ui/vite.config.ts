// Builds the dashboard page into ../static, which nandi/dashboard/server.py serves.
// `npm run dev` proxies /api to a running `python -m nandi dashboard` (default port 8766);
// open the dev page once through the dashboard's sign-in link so the cookie is set.
import { defineConfig } from "vite";

const api = `http://127.0.0.1:${process.env.NANDI_DASHBOARD_PORT || 8766}`;

export default defineConfig({
  base: "/",
  build: { outDir: "../static", emptyOutDir: true, assetsDir: "assets", target: "es2022", sourcemap: false },
  server: { host: "127.0.0.1", proxy: { "/api": { target: api, changeOrigin: true } } },
});
