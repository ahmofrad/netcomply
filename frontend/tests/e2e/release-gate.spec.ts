import { expect, test, type APIRequestContext } from "@playwright/test";

/**
 * The release-gate flow (TESTING.md §29/§39) through the real UI against the
 * isolated E2E stack (docker-compose.e2e.yml, mock AI provider — no LLM in
 * the gate):
 *
 * login → add/test device → chat read → chat write → review plan → approve
 * exact plan version → execute → verify → restore port → history.
 *
 * Prerequisites:
 *   docker compose -f docker-compose.yml -f docker-compose.e2e.yml -p netcomply-e2e up -d --build
 *   E2E_BASE_URL=http://localhost:13000 npx playwright test
 */

const ADMIN = { username: "admin", password: "netcomply-dev" };

async function apiLogin(request: APIRequestContext): Promise<Record<string, string>> {
  const login = await request.post("/api/v1/auth/login", { data: ADMIN });
  expect(login.ok()).toBeTruthy();
  const token = (await login.json()).access_token;
  return { Authorization: `Bearer ${token}` };
}

async function seedFakeDevice(
  request: APIRequestContext,
  headers: Record<string, string>,
): Promise<{ id: string; hostname: string }> {
  const profile = await request.post("/api/v1/credential-profiles", {
    headers,
    data: { name: `E2E ${Date.now()}`, secret: { username: "u", password: "p" } },
  });
  expect(profile.ok()).toBeTruthy();
  const hostname = `SW-E2E-${Math.floor(Math.random() * 90000) + 10000}`;
  // Random IP; retry once on the off chance of a uniqueness clash.
  for (let attempt = 0; attempt < 2; attempt++) {
    const ip = `10.250.${Math.floor(Math.random() * 200) + 1}.${
      Math.floor(Math.random() * 200) + 1
    }`;
    const device = await request.post("/api/v1/devices", {
      headers,
      data: {
        hostname,
        management_ip: ip,
        vendor: "fake",
        platform: "fake",
        device_type: "switch",
        site: { name: "E2E", create: true },
        role: "access",
        credential_profile_id: (await profile.json()).id,
      },
    });
    if (device.ok()) return (await device.json()) as { id: string; hostname: string };
    if (attempt === 1) expect(device.ok()).toBeTruthy();
  }
  throw new Error("unreachable");
}

async function uiLogin(page: import("@playwright/test").Page) {
  await page.goto("/login");
  await page.getByLabel(/username/i).fill(ADMIN.username);
  await page.getByLabel(/password/i).fill(ADMIN.password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(/\/chat/);
}

/** Send a chat message and wait for the assistant reply to settle. */
async function chat(page: import("@playwright/test").Page, message: string) {
  await page.goto("/chat");
  await page.getByLabel(/network request/i).fill(message);
  await page.getByRole("button", { name: /send/i }).click();
}

/** Find the latest AWAITING_APPROVAL task (isolated stack, serial tests). */
async function awaitingTaskId(
  request: APIRequestContext,
  headers: Record<string, string>,
): Promise<string> {
  for (let i = 0; i < 30; i++) {
    const resp = await request.get("/api/v1/tasks?status=AWAITING_APPROVAL&limit=5", { headers });
    const items = (await resp.json()).items ?? [];
    if (items.length > 0) return items[0].id as string;
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error("No AWAITING_APPROVAL task found");
}

test.beforeEach(async ({ page }) => {
  const ok = await page
    .request.get("/api/health")
    .then((r) => r.ok())
    .catch(() => false);
  test.skip(!ok, "E2E stack not running (docker-compose.e2e.yml)");
});

test("login and navigate to devices", async ({ page }) => {
  await uiLogin(page);
  await expect(page.getByRole("heading", { name: /netcomply chat/i })).toBeVisible();

  await page.getByRole("link", { name: /devices/i }).click();
  await expect(page).toHaveURL(/\/devices/);
  await expect(page.getByRole("heading", { name: "Devices" })).toBeVisible();
});

test("release gate: read, write with approval, execution, restore, history", async ({
  page,
  request,
}) => {
  test.setTimeout(180_000);
  const headers = await apiLogin(request);
  const device = await seedFakeDevice(request, headers);
  const hostname = device.hostname;

  // Device connectivity test via API (UI button is covered on the device page).
  const connTest = await request.post(`/api/v1/devices/${device.id}/test`, { headers });
  expect(connTest.ok()).toBeTruthy();

  await uiLogin(page);

  // 1. Read-only interface query through chat (§39 step 3).
  await chat(page, `Show me down interfaces on ${hostname}`);
  await expect(page.getByText(/matching interface/i).first()).toBeVisible({ timeout: 30_000 });

  // 2. Write request through chat (§39 step 4) → plan awaiting approval.
  await chat(page, `shutdown Gi1/0/15 on ${hostname}`);
  await expect(page.getByText(/waiting for approval/i).first()).toBeVisible({ timeout: 30_000 });

  // 3. Review the plan in the approval UX (§39 step 5).
  const taskId = await awaitingTaskId(request, headers);
  await page.goto(`/approvals/${taskId}`);
  await expect(page.getByText(/plan version/i).first()).toBeVisible();
  await expect(page.getByText("Gi1/0/15").first()).toBeVisible();
  await expect(page.getByText(/admin down/i).first()).toBeVisible();

  // 4. Approve the exact plan version, then execute (§39 steps 6-8).
  await page.getByRole("button", { name: /approve plan v1/i }).click();
  await page.getByRole("button", { name: /execute now/i }).click();
  await expect(page).toHaveURL(new RegExp(`/tasks/${taskId}`));

  // 5. Observe execution and verification (§39 step 9).
  await expect(page.getByText("SUCCESS").first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("VERIFIED").first()).toBeVisible();

  // 6. Restore the port through the same approved path (§39 step 11).
  await chat(page, `no shutdown Gi1/0/15 on ${hostname}`);
  await expect(page.getByText(/waiting for approval/i).first()).toBeVisible({ timeout: 30_000 });
  const restoreId = await awaitingTaskId(request, headers);
  await page.goto(`/approvals/${restoreId}`);
  await page.getByRole("button", { name: /approve plan v1/i }).click();
  await page.getByRole("button", { name: /execute now/i }).click();
  await expect(page.getByText("SUCCESS").first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("VERIFIED").first()).toBeVisible();

  // 7. History shows the completed tasks (§39 step 10).
  await page.goto("/history");
  await expect(page.getByText(new RegExp(`shutdown Gi1/0/15 on ${hostname}`)).first()).toBeVisible({
    timeout: 15_000,
  });
});
