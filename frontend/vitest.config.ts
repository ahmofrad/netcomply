import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["lib/**/*.test.ts", "components/**/*.test.tsx"],
    // Playwright E2E lives in tests/e2e and runs via `npx playwright test`,
    // never under vitest.
    exclude: ["tests/e2e/**", "node_modules/**"],
  },
});
