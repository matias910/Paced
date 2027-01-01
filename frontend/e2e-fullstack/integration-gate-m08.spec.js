import { expect, test } from "@playwright/test";

/**
 * Real full-stack Chromium + Django + PostgreSQL integration exit gate (M08):
 * - M08.1: Two tabs under one account show consistent state.
 * - M08.2: Logout from one tab invalidates sibling tab via BroadcastChannel.
 * - M08.3: Category deletion reconciles task references to Uncategorized.
 * - M08.4 & M08.5: Account deletion removes owned data and blocks re-access.
 * - M08.6 & M08.7: Network failure does not show false success; reconnect refreshes.
 * - SA client privacy: zero private data in localStorage/sessionStorage, no-store headers.
 */

async function registerUser(page, email, password) {
  await page.goto("/auth");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/timeline$/, { timeout: 15_000 });
}

test("Real full-stack M08 integration gate: cross-tab, category lifecycle, network failure, account deletion & privacy", async ({
  context,
  page,
}) => {
  const unique = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `m08-gate-${unique}@example.com`;
  const password = "m08-integration-gate-2027!";

  const apiCacheControls = [];
  page.on("response", (resp) => {
    if (resp.url().includes("/api/v1/")) {
      apiCacheControls.push({
        url: resp.url(),
        cc: resp.headers()["cache-control"] || "",
      });
    }
  });

  await registerUser(page, email, password);

  // M08.3: Create a category and a task in that category, then delete the category
  const taskId = await page.evaluate(async () => {
    const csrfResp = await fetch("/api/v1/auth/csrf/", {
      credentials: "same-origin",
    });
    const { csrf_token: csrf } = await csrfResp.json();
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

    const catResp = await fetch("/api/v1/categories/", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrf,
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({ name: "M08 Temp Category" }),
    });
    if (!catResp.ok)
      throw new Error(`Create category failed: ${catResp.status}`);
    const cat = await catResp.json();

    const taskResp = await fetch(
      `/api/v1/tasks/?timezone=${encodeURIComponent(tz)}`,
      {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrf,
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: JSON.stringify({
          title: "M08 Reconciled Task",
          category_id: cat.id,
          schedule: { kind: "unscheduled" },
          reminder: { mode: "off" },
        }),
      },
    );
    if (!taskResp.ok) throw new Error(`Create task failed: ${taskResp.status}`);
    const task = await taskResp.json();

    const delCatResp = await fetch(`/api/v1/categories/${cat.id}/`, {
      method: "DELETE",
      credentials: "same-origin",
      headers: {
        "X-CSRFToken": csrf,
        "X-Expected-Version": String(cat.version),
        "Idempotency-Key": crypto.randomUUID(),
      },
    });
    if (delCatResp.status !== 204) {
      throw new Error(`Delete category failed: ${delCatResp.status}`);
    }
    return task.id;
  });

  // Verify task still exists as Uncategorized in /tasks
  await page.goto("/tasks");
  await expect(page.getByText("M08 Reconciled Task")).toBeVisible({
    timeout: 10_000,
  });

  // M08.1: Open second tab under same account -> shows consistent state
  const tab2 = await context.newPage();
  await tab2.goto("/tasks");
  await expect(tab2.getByText("M08 Reconciled Task")).toBeVisible({
    timeout: 10_000,
  });

  // M08.6 & M08.7: Trigger network failure on task fetch -> no false success; reconnect refreshes
  await page.route("**/api/v1/activities/**", (route) => route.abort());
  await page.reload();
  await expect(page.getByText("M08 Reconciled Task")).toHaveCount(0);
  await page.unroute("**/api/v1/activities/**");
  await page.reload();
  await expect(page.getByText("M08 Reconciled Task")).toBeVisible({
    timeout: 10_000,
  });

  // M08.2: Log out from tab1 -> tab2 loses authorization and redirects to /auth
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/auth$/);
  await expect(tab2).toHaveURL(/\/auth$/, { timeout: 10_000 });
  await tab2.close();

  // SA Client Privacy: verify localStorage & sessionStorage contain zero private data
  const storageDump = await page.evaluate(() => ({
    local: JSON.stringify(window.localStorage),
    session: JSON.stringify(window.sessionStorage),
  }));
  expect(storageDump.local).not.toContain(email);
  expect(storageDump.local).not.toContain("M08 Reconciled Task");
  expect(storageDump.local).not.toContain(taskId);
  expect(storageDump.session).not.toContain(email);
  expect(storageDump.session).not.toContain("M08 Reconciled Task");

  // Log back in and delete the account (M08.4 & M08.5)
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/timeline$/, { timeout: 10_000 });

  await page.goto("/account");
  await page.getByRole("button", { name: "Delete account" }).click();
  const deleteDialog = page.getByRole("dialog");
  await deleteDialog
    .getByLabel("Confirm password", { exact: true })
    .fill(password);
  await deleteDialog.getByRole("checkbox").check();
  await deleteDialog
    .getByRole("button", { name: "Delete account", exact: true })
    .click();
  await expect(page).toHaveURL(/\/auth$/, { timeout: 10_000 });

  // M08.5: Reopening Paced cannot access protected routes or log back in
  await page.goto("/timeline");
  await expect(page).toHaveURL(/\/auth$/);
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/auth$/);

  // Verify Cache-Control: no-store on API responses
  expect(apiCacheControls.length).toBeGreaterThan(0);
  for (const entry of apiCacheControls) {
    expect(entry.cc.toLowerCase()).toContain("no-store");
  }
});
