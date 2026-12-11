import { defineConfig, devices } from "@playwright/test";

/**
 * E2E against the live Docker stack (TESTING.md §29).
 *
 * Prerequisites:
 *   docker compose up -d --build
 *   npx playwright install chromium   # one-time, needs network access
 *
 * Run: npx playwright test
 */
export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 60_000,
  retries: 0,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    video: { mode: "retain-on-failure" },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
