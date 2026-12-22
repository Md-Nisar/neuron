import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The dev server listens on loopback only. Open it as http://localhost:5173: that is the one
// origin the Keycloak realm allows (127.0.0.1 gets "Invalid parameter: redirect_uri").
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } },
  server: { host: "127.0.0.1", port: 5173, strictPort: true },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name(id) {
                if (
                  id.includes("node_modules/react-markdown") ||
                  id.includes("node_modules/micromark") ||
                  id.includes("node_modules/unist") ||
                  id.includes("node_modules/vfile")
                ) {
                  return "markdown";
                }
                if (id.includes("node_modules/radix-ui") || id.includes("node_modules/@radix-ui")) {
                  return "radix";
                }
                if (id.includes("node_modules/lucide-react")) {
                  return "icons";
                }
                // ADR 0018: the chart renderer, loaded only when a chart is drawn.
                if (
                  id.includes("node_modules/vega") ||
                  id.includes("node_modules/d3-") ||
                  id.includes("node_modules/topojson-client")
                ) {
                  return "vega";
                }
                return null;
              },
            },
          ],
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    // Playwright specs under e2e/ run with `npm run e2e`, not here.
    exclude: ["e2e/**", "node_modules/**"],
    // Whole-app keyboard and network tests take a few seconds each; leave room on a busy machine.
    testTimeout: 15_000,
  },
});
