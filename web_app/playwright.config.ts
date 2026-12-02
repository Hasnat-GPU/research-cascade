import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests",
  testMatch: "research.spec.ts",
  use: {
    baseURL: "http://127.0.0.1:3167",
    reducedMotion: "reduce",
    launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1366, height: 900 } } },
    { name: "mobile", use: { viewport: { width: 390, height: 844 } } },
  ],
  webServer: {
    env: {
      NEXT_PUBLIC_SUPABASE_URL: "http://127.0.0.1:3168",
      NEXT_PUBLIC_SUPABASE_ANON_KEY: "synthetic-public-key",
    },
    command: "npm run dev -- --hostname 127.0.0.1 --port 3167",
    url: "http://127.0.0.1:3167",
    timeout: 120000,
  },
});
