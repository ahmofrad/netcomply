import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  // Component tests (.tsx) need a JSX transform and the `@/` alias from
  // tsconfig.json. Next.js handles both at build time, but Vitest does not:
  // tsconfig's `jsx: "preserve"` leaves JSX untransformed, and Vite does not
  // read `paths`. Without these, no `.tsx` file can be imported by a test.
  oxc: { jsx: { runtime: "automatic" } },
  resolve: {
    alias: { "@": fileURLToPath(new URL(".", import.meta.url)) },
  },
  test: {
    include: ["lib/**/*.test.ts", "components/**/*.test.tsx"],
    // Playwright E2E lives in tests/e2e and runs via `npx playwright test`,
    // never under vitest.
    exclude: ["tests/e2e/**", "node_modules/**"],
  },
});
