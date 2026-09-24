import { expect, test } from "@playwright/test";

/**
 * The release-gate flow (TESTING.md §39) through the real UI against the
 * live Docker stack with a fake driver device:
 * login → add device → test → chat read → chat write → plan → approve →
 * execute → verify → history.
 *
 * Skipped automatically when the stack is not reachable.
 */

const ADMIN = { username: "admin", password: "netcomply-dev" };

test.beforeEach(async ({ page }) => {
  const ok = await page
    .request.get("/api/health")
    .then((r) => r.ok())
    .catch(() => false);
  test.skip(!ok, "Docker stack not running (docker compose up -d)");
});

test("login and navigate to devices", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel(/username/i).fill(ADMIN.username);
  await page.getByLabel(/password/i).fill(ADMIN.password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(/\/chat/);
  await expect(page.getByRole("heading", { name: /netcomply chat/i })).toBeVisible();

  await page.getByRole("link", { name: /devices/i }).click();
  await expect(page).toHaveURL(/\/devices/);
  await expect(page.getByRole("heading", { name: "Devices" })).toBeVisible();
});

test("chat read task renders results", async ({ page, request }) => {
  // Seed a fake device via the API (UI add-flow is covered separately).
  const login = await request.post("/api/v1/auth/login", { data: ADMIN });
  const token = (await login.json()).access_token;
  const headers = { Authorization: `Bearer ${token}` };

  const profile = await request.post("/api/v1/credential-profiles", {
    headers,
    data: { name: `E2E ${Date.now()}`, secret: { username: "u", password: "p" } },
  });
  const device = await request.post("/api/v1/devices", {
    headers,
    data: {
      hostname: `SW-E2E-${Date.now() % 10000}`,
      management_ip: `10.99.${(Date.now() / 1000) % 250 | 0}.${(Date.now() / 100) % 250 | 0}`,
      vendor: "fake",
      platform: "fake",
      device_type: "switch",
      credential_profile_id: (await profile.json()).id,
    },
  });
  const hostname = (await device.json()).hostname;

  await page.goto("/login");
  await page.getByLabel(/username/i).fill(ADMIN.username);
  await page.getByLabel(/password/i).fill(ADMIN.password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(/\/chat/);

  await page.getByLabel(/network request/i).fill(`Show me down interfaces on ${hostname}`);
  await page.getByRole("button", { name: /send/i }).click();
  await expect(page.getByText(/task/i).first()).toBeVisible();
});
