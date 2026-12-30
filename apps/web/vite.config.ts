import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development the API runs on its own port; in production it serves this app itself.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
  test: { include: ["src/**/*.test.ts"] }, // e2e/ is for Playwright
  build: { assetsInlineLimit: 0 }, // the content security policy allows no inline fonts
});
