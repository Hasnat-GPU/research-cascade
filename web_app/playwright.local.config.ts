import { defineConfig } from "@playwright/test";
// Full local stack: demo/local/compose.yaml must be running (see HANDOFF.md).
export default defineConfig({
  testDir: "./tests",
  testMatch: "local.spec.ts",
  globalSetup: "./tests/local.setup.ts",
  workers: 1,
  timeout: 180000,
  expect: { timeout: 15000 },
  use: {
    baseURL: "http://127.0.0.1:3170",
    reducedMotion: "reduce",
    viewport: { width: 1366, height: 900 },
    launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  },
  webServer: {
    command: "npm run dev:local",
    url: "http://127.0.0.1:3170",
    timeout: 180000,
    reuseExistingServer: true,
  },
});
