import { expect, test } from "@playwright/test";

function mockAuthAndWorkspace(
  page,
  { authenticatedRef, onUpcoming, onObserve, onClaim },
) {
  return page.route("**/api/v1/**", async (route) => {
    const url = route.request().url();
    const method = route.request().method();

    if (url.includes("/api/v1/auth/csrf/") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ csrf_token: "mock-csrf-m05" }),
      });
    }
    if (url.includes("/api/v1/account/") && method === "GET") {
      if (!authenticatedRef.value) {
        return route.fulfill({
          status: 403,
          contentType: "application/json",
          body: JSON.stringify({
            code: "AUTHENTICATION_REQUIRED",
            message: "Authentication is required.",
          }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "00000000-0000-4000-8000-000000000205",
          email: "m05@example.com",
        }),
      });
    }
    if (url.includes("/api/v1/auth/logout/") && method === "POST") {
      authenticatedRef.value = false;
      return route.fulfill({ status: 204 });
    }
    if (
      url.includes("/api/v1/reminder-delivery/upcoming/") &&
      method === "GET"
    ) {
      return onUpcoming(route);
    }
    if (
      url.includes("/api/v1/reminder-delivery/observe/") &&
      method === "POST"
    ) {
      return onObserve(route);
    }
    if (url.includes("/api/v1/reminder-delivery/claim/") && method === "POST") {
      return onClaim(route);
    }
    // Minimal workspace stubs so Settings/Timeline mount cleanly
    if (url.includes("/api/v1/overview/")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          overdue: 0,
          pending: 0,
          completed: 0,
          inbox: 0,
        }),
      });
    }
    if (url.includes("/api/v1/categories/")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ results: [] }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ results: [], items: [] }),
    });
  });
}

test.describe("M05 browser reminder delivery & permissions (Playwright)", () => {
  test("delivers in-app reminder when focused even if desktop permission is denied (M05.2/M05.5)", async ({
    page,
  }) => {
    const auth = { value: true };
    const now = Date.now();
    const triggerIso = new Date(now + 1200).toISOString();
    const expiresIso = new Date(now + 30_000).toISOString();
    let claimCount = 0;

    await page.addInitScript(() => {
      function FakeNotification() {}
      FakeNotification.permission = "denied";
      FakeNotification.requestPermission = async () => "denied";
      window.Notification = FakeNotification;
    });

    await mockAuthAndWorkspace(page, {
      authenticatedRef: auth,
      onUpcoming: (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            server_now: new Date().toISOString(),
            window_end: new Date(Date.now() + 30 * 60_000).toISOString(),
            complete: true,
            items: [
              {
                activity_kind: "task",
                activity_id: "11111111-1111-4111-8111-111111111111",
                trigger_at: triggerIso,
                trigger_ref: "trig-m05-denied",
                title: "Design Sync",
                timing: { kind: "timed", offset_minutes: 5 },
              },
            ],
          }),
        }),
      onObserve: (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            server_now: new Date().toISOString(),
            results: [
              {
                trigger_ref: "trig-m05-denied",
                status: "accepted",
                observation_ref: "obs-m05-denied",
                trigger_at: triggerIso,
                expires_at: expiresIso,
                reason_code: null,
              },
            ],
          }),
        }),
      onClaim: (route) => {
        claimCount += 1;
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            claim_id: "claim-m05-denied",
            activity_kind: "task",
            activity_id: "11111111-1111-4111-8111-111111111111",
            channel: "in_app",
            trigger_at: triggerIso,
            grant_expires_at: new Date(Date.now() + 15_000).toISOString(),
            server_now: new Date().toISOString(),
            display: {
              title: "Design Sync",
              timing: { kind: "timed", offset_minutes: 5 },
            },
          }),
        });
      },
    });

    await page.goto("/settings");
    await expect(page.getByTestId("notification-permission-status")).toHaveText(
      "Blocked in browser",
    );

    const toast = page.getByTestId("in-app-reminder-toast");
    await expect(toast).toBeVisible({ timeout: 8000 });
    await expect(toast).toContainText("Design Sync");
    await expect(toast).toContainText("Starts in 5 minutes");
    expect(claimCount).toBe(1);

    await page
      .getByRole("button", { name: /Dismiss reminder for Design Sync/i })
      .click();
    await expect(toast).toHaveCount(0);
  });

  test("two competing tabs result in at most one notification and zero duplicate claims (M05.3/M05.4)", async ({
    context,
  }) => {
    const auth = { value: true };
    const now = Date.now();
    const triggerIso = new Date(now + 1500).toISOString();
    const expiresIso = new Date(now + 30_000).toISOString();
    let alreadyClaimed = false;
    let admittedCount = 0;

    const setupTab = async (tab) => {
      await mockAuthAndWorkspace(tab, {
        authenticatedRef: auth,
        onUpcoming: (route) =>
          route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              server_now: new Date().toISOString(),
              window_end: new Date(Date.now() + 30 * 60_000).toISOString(),
              complete: true,
              items: alreadyClaimed
                ? []
                : [
                    {
                      activity_kind: "task",
                      activity_id: "22222222-2222-4222-8222-222222222222",
                      trigger_at: triggerIso,
                      trigger_ref: "trig-m05-two-tabs",
                      title: "Single Delivery Check",
                      timing: { kind: "timed", offset_minutes: 0 },
                    },
                  ],
            }),
          }),
        onObserve: (route) =>
          route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              server_now: new Date().toISOString(),
              results: [
                {
                  trigger_ref: "trig-m05-two-tabs",
                  status: alreadyClaimed ? "rejected" : "accepted",
                  observation_ref: alreadyClaimed ? null : "obs-m05-two-tabs",
                  trigger_at: triggerIso,
                  expires_at: expiresIso,
                  reason_code: alreadyClaimed
                    ? "REMINDER_ALREADY_CLAIMED"
                    : null,
                },
              ],
            }),
          }),
        onClaim: (route) => {
          if (alreadyClaimed) {
            return route.fulfill({
              status: 409,
              contentType: "application/json",
              body: JSON.stringify({
                code: "REMINDER_ALREADY_CLAIMED",
                message: "Already claimed.",
              }),
            });
          }
          alreadyClaimed = true;
          admittedCount += 1;
          return route.fulfill({
            status: 200,
            contentType: "application/json",
            body: JSON.stringify({
              claim_id: "claim-m05-two-tabs",
              activity_kind: "task",
              activity_id: "22222222-2222-4222-8222-222222222222",
              channel: "in_app",
              trigger_at: triggerIso,
              grant_expires_at: new Date(Date.now() + 15_000).toISOString(),
              server_now: new Date().toISOString(),
              display: {
                title: "Single Delivery Check",
                timing: { kind: "timed", offset_minutes: 0 },
              },
            }),
          });
        },
      });
    };

    const tab1 = await context.newPage();
    const tab2 = await context.newPage();
    await setupTab(tab1);
    await setupTab(tab2);

    await tab1.goto("/settings");
    await tab2.goto("/settings");
    await tab1.bringToFront();

    await expect
      .poll(
        async () => {
          const c1 = await tab1.getByTestId("in-app-reminder-toast").count();
          const c2 = await tab2.getByTestId("in-app-reminder-toast").count();
          return c1 + c2;
        },
        { timeout: 8000 },
      )
      .toBe(1);

    // Wait briefly to confirm no second duplicate appears
    await tab1.waitForTimeout(800);
    const totalToasts =
      (await tab1.getByTestId("in-app-reminder-toast").count()) +
      (await tab2.getByTestId("in-app-reminder-toast").count());
    expect(totalToasts).toBe(1);
    expect(admittedCount).toBe(1);

    await tab1.close();
    await tab2.close();
  });

  test("logout before trigger suppresses delivery and clears coordinator (M05.6)", async ({
    page,
  }) => {
    const auth = { value: true };
    const now = Date.now();
    const triggerIso = new Date(now + 2500).toISOString();
    const expiresIso = new Date(now + 30_000).toISOString();
    let claimCalled = false;

    await mockAuthAndWorkspace(page, {
      authenticatedRef: auth,
      onUpcoming: (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            server_now: new Date().toISOString(),
            window_end: new Date(Date.now() + 30 * 60_000).toISOString(),
            complete: true,
            items: [
              {
                activity_kind: "task",
                activity_id: "33333333-3333-4333-8333-333333333333",
                trigger_at: triggerIso,
                trigger_ref: "trig-m05-logout",
                title: "Should Not Fire",
                timing: { kind: "timed", offset_minutes: 0 },
              },
            ],
          }),
        }),
      onObserve: (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            server_now: new Date().toISOString(),
            results: [
              {
                trigger_ref: "trig-m05-logout",
                status: "accepted",
                observation_ref: "obs-m05-logout",
                trigger_at: triggerIso,
                expires_at: expiresIso,
                reason_code: null,
              },
            ],
          }),
        }),
      onClaim: (route) => {
        claimCalled = true;
        return route.fulfill({
          status: 403,
          contentType: "application/json",
          body: JSON.stringify({ code: "AUTHENTICATION_REQUIRED" }),
        });
      },
    });

    await page.goto("/settings");
    await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();

    // Log out BEFORE trigger_at
    await page.getByRole("button", { name: "Sign out" }).click();
    await page.getByRole("button", { name: "Log out" }).click();
    await expect(page).toHaveURL(/\/auth$/);

    // Wait past trigger_at and confirm no claim and no toast
    await page.waitForTimeout(3000);
    expect(claimCalled).toBe(false);
    await expect(page.getByTestId("in-app-reminder-toast")).toHaveCount(0);
  });

  test("expired grant in transit is suppressed and never displayed (RT21)", async ({
    page,
  }) => {
    const auth = { value: true };
    const now = Date.now();
    const triggerIso = new Date(now + 1000).toISOString();
    const expiresIso = new Date(now + 30_000).toISOString();

    await mockAuthAndWorkspace(page, {
      authenticatedRef: auth,
      onUpcoming: (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            server_now: new Date().toISOString(),
            window_end: new Date(Date.now() + 30 * 60_000).toISOString(),
            complete: true,
            items: [
              {
                activity_kind: "task",
                activity_id: "44444444-4444-4444-8444-444444444444",
                trigger_at: triggerIso,
                trigger_ref: "trig-m05-expired",
                title: "Expired Grant",
                timing: { kind: "timed", offset_minutes: 0 },
              },
            ],
          }),
        }),
      onObserve: (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            server_now: new Date().toISOString(),
            results: [
              {
                trigger_ref: "trig-m05-expired",
                status: "accepted",
                observation_ref: "obs-m05-expired",
                trigger_at: triggerIso,
                expires_at: expiresIso,
                reason_code: null,
              },
            ],
          }),
        }),
      onClaim: (route) =>
        route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            claim_id: "claim-m05-expired",
            activity_kind: "task",
            activity_id: "44444444-4444-4444-8444-444444444444",
            channel: "in_app",
            trigger_at: triggerIso,
            // Grant already expired relative to server_now
            grant_expires_at: new Date(Date.now() - 5000).toISOString(),
            server_now: new Date().toISOString(),
            display: {
              title: "Expired Grant",
              timing: { kind: "timed", offset_minutes: 0 },
            },
          }),
        }),
    });

    await page.goto("/settings");
    await page.waitForTimeout(2200);
    await expect(page.getByTestId("in-app-reminder-toast")).toHaveCount(0);
  });
});
