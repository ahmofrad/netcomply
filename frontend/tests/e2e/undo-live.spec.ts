import { expect, test, type APIRequestContext } from "@playwright/test";

const ADMIN = { username: "admin", password: "netcomply-dev" };

async function apiLogin(request: APIRequestContext): Promise<Record<string, string>> {
  const login = await request.post("/api/v1/auth/login", { data: ADMIN });
  expect(login.ok()).toBeTruthy();
  const token = (await login.json()).access_token;
  return { Authorization: `Bearer ${token}` };
}

async function uiLogin(page: import("@playwright/test").Page) {
  await page.goto("/login");
  await page.getByLabel(/username/i).fill(ADMIN.username);
  await page.getByLabel(/password/i).fill(ADMIN.password);
  await page.getByRole("button", { name: /sign in/i }).click();
  await expect(page).toHaveURL(/\/chat/);
}

test.beforeEach(async ({ page }) => {
  const ok = await page
    .request.get("/api/health")
    .then((r) => r.ok())
    .catch(() => false);
  test.skip(!ok, "Live stack not running (docker compose up -d --build)");
});

test("undo works for chat delete and user disable", async ({ page, request }) => {
  test.setTimeout(120_000);
  const headers = await apiLogin(request);
  const title = `Undo check ${Date.now()}`;
  const session = await request.post("/api/v1/chat/sessions", { headers });
  expect(session.ok()).toBeTruthy();
  const sessionId = (await session.json()).id;
  await request.patch(`/api/v1/chat/sessions/${sessionId}`, {
    headers,
    data: { title },
  });

  const username = `undo-ui-${Date.now().toString().slice(-6)}`;
  const user = await request.post("/api/v1/users", {
    headers,
    data: { username, password: "passw0rd!23", display_name: "", roles: ["viewer"] },
  });
  expect(user.ok()).toBeTruthy();

  await uiLogin(page);

  // Chat: delete, then undo.
  await page.goto("/chat");
  const row = page.getByText(title, { exact: false }).first();
  await expect(row).toBeVisible();
  await page.getByLabel(`Remove chat ${title}`).click();
  await page.getByRole("button", { name: "Remove chat", exact: true }).click();
  await expect(page.getByText(title, { exact: false })).toHaveCount(0);
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(page.getByText("Chat restored.")).toBeVisible();
  await expect(page.getByText(title, { exact: false }).first()).toBeVisible();

  // Users: disable, then undo.
  await page.goto("/settings/users");
  const urow = page.getByRole("row", { name: new RegExp(username) });
  await expect(urow).toContainText("Active");
  await urow.getByRole("button", { name: "Disable" }).click();
  await page.getByRole("button", { name: "Disable user" }).click();
  await expect(urow).toContainText("Disabled");
  await page.getByRole("button", { name: "Undo" }).click();
  await expect(urow).toContainText("Active");
  await expect(page.getByRole("button", { name: "Enable" })).toHaveCount(0);

  // Direct Enable button on a disabled row.
  await urow.getByRole("button", { name: "Disable" }).click();
  await page.getByRole("button", { name: "Disable user" }).click();
  await expect(urow).toContainText("Disabled");
  await urow.getByRole("button", { name: "Enable" }).click();
  await expect(urow).toContainText("Active");
});
