import { expect, test } from "@playwright/test";

/**
 * Real full-stack Chromium + Django + PostgreSQL acceptance for Phase 06.5 M05:
 * - M05.1 / M05.2: Short future timed reminder discovered, observed, claimed, and shown in-app.
 * - M05.3 / M05.4: Two tabs competing for one reminder -> exactly one notification.
 * - M05.5: Denied desktop permission -> honest Settings state + in-app still works.
 * - M05.6: Logout before trigger -> no notification delivered.
 * - M05.7: Changing task schedule before trigger -> old reminder suppressed.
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

async function createShortFutureTaskViaBrowser(
  page,
  { title, secondsFromNow },
) {
  return page.evaluate(
    async ({ taskTitle, offsetSeconds }) => {
      const csrfResp = await fetch("/api/v1/auth/csrf/", {
        credentials: "same-origin",
      });
      const { csrf_token: csrfToken } = await csrfResp.json();
      const startMs = Date.now() + offsetSeconds * 1000;
      const dueMs = startMs + 30 * 60 * 1000;
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

      const resp = await fetch(
        `/api/v1/tasks/?timezone=${encodeURIComponent(tz)}`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
            "Idempotency-Key": crypto.randomUUID(),
          },
          body: JSON.stringify({
            title: taskTitle,
            schedule: {
              kind: "timed",
              start_at: new Date(startMs).toISOString(),
              due_at: new Date(dueMs).toISOString(),
            },
            reminder: {
              mode: "custom",
              timing: {
                kind: "timed",
                offset_minutes: 0,
              },
            },
          }),
        },
      );
      if (!resp.ok) {
        throw new Error(
          `Create task failed: ${resp.status} ${await resp.text()}`,
        );
      }
      const data = await resp.json();
      window.dispatchEvent(new CustomEvent("paced:schedule-mutated"));
      return data;
    },
    { taskTitle: title, offsetSeconds: secondsFromNow },
  );
}

test.describe("Real full-stack M05 reminder delivery (PostgreSQL + Chromium)", () => {
  test("M05.1-M05.5: creates short future reminder, delivers once across two tabs even when desktop permission denied", async ({
    context,
    page,
  }) => {
    const unique = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    const email = `m05-e2e-${unique}@example.com`;
    const password = "m05-browser-reminders-pass-2027!";

    await page.addInitScript(() => {
      function DeniedNotification() {}
      DeniedNotification.permission = "denied";
      DeniedNotification.requestPermission = async () => "denied";
      window.Notification = DeniedNotification;
    });

    await registerUser(page, email, password);

    // Verify Settings shows honest denied state (M05.5 & M05.8)
    await page.goto("/settings");
    await expect(page.getByTestId("notification-permission-status")).toHaveText(
      "Blocked in browser",
    );
    await expect(
      page.getByText(/In-app reminders still appear while Paced is open/i),
    ).toBeVisible();

    // Open second tab for the same account (M05.3)
    const tab2 = await context.newPage();
    await tab2.goto("/timeline");
    await expect(tab2).toHaveURL(/\/timeline$/);

    // Bring tab1 to front and create a timed task starting in 5 seconds (offset 0 -> triggers in ~5s)
    await page.bringToFront();
    await createShortFutureTaskViaBrowser(page, {
      title: "M05 Live Reminder",
      secondsFromNow: 5,
    });

    // Wait for reminder toast across both tabs: total count MUST be exactly 1
    await expect
      .poll(
        async () => {
          const c1 = await page.getByTestId("in-app-reminder-toast").count();
          const c2 = await tab2.getByTestId("in-app-reminder-toast").count();
          return c1 + c2;
        },
        { timeout: 15_000 },
      )
      .toBe(1);

    const activeToast =
      (await page.getByTestId("in-app-reminder-toast").count()) > 0
        ? page.getByTestId("in-app-reminder-toast")
        : tab2.getByTestId("in-app-reminder-toast");
    await expect(activeToast).toContainText("M05 Live Reminder");

    // Ensure no duplicate appears after another 2s
    await page.waitForTimeout(2000);
    const finalTotal =
      (await page.getByTestId("in-app-reminder-toast").count()) +
      (await tab2.getByTestId("in-app-reminder-toast").count());
    expect(finalTotal).toBe(1);

    await tab2.close();
  });

  test("M05.7 & M05.6: rescheduling suppresses old reminder, and logout suppresses pending reminder", async ({
    page,
  }) => {
    const unique = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    const email = `m05-suppress-${unique}@example.com`;
    const password = "m05-suppress-pass-2027!";

    await registerUser(page, email, password);

    // M05.7: Create task triggering in 5s, then reschedule it 2 hours into the future
    const created = await createShortFutureTaskViaBrowser(page, {
      title: "M05 Rescheduled Task",
      secondsFromNow: 5,
    });

    await page.waitForTimeout(1000);
    await page.evaluate(async (task) => {
      const csrfResp = await fetch("/api/v1/auth/csrf/", {
        credentials: "same-origin",
      });
      const { csrf_token: csrfToken } = await csrfResp.json();
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
      const futureStart = Date.now() + 2 * 60 * 60 * 1000;
      const futureDue = futureStart + 30 * 60 * 1000;

      const resp = await fetch(
        `/api/v1/tasks/${task.id}/?timezone=${encodeURIComponent(tz)}`,
        {
          method: "PATCH",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
            "X-Expected-Version": String(task.version),
          },
          body: JSON.stringify({
            schedule: {
              kind: "timed",
              start_at: new Date(futureStart).toISOString(),
              due_at: new Date(futureDue).toISOString(),
            },
          }),
        },
      );
      if (!resp.ok) {
        throw new Error(`Patch failed: ${resp.status}`);
      }
      window.dispatchEvent(new CustomEvent("paced:schedule-mutated"));
    }, created);

    // Wait past the original 5s trigger -> must NOT fire
    await page.waitForTimeout(5500);
    await expect(page.getByTestId("in-app-reminder-toast")).toHaveCount(0);

    // M05.6: Create another task triggering in 4s, then log out immediately
    await createShortFutureTaskViaBrowser(page, {
      title: "M05 Logout Suppressed",
      secondsFromNow: 4,
    });
    await page.waitForTimeout(600);
    await page.goto("/settings");
    await page.getByRole("button", { name: "Sign out" }).click();
    await page.getByRole("button", { name: "Log out" }).click();
    await expect(page).toHaveURL(/\/auth$/);

    await page.waitForTimeout(4500);
    await expect(page.getByTestId("in-app-reminder-toast")).toHaveCount(0);
  });
});
