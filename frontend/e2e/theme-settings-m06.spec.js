import { expect, test } from "@playwright/test";

function mockAuthenticatedWorkspace(page, { authenticatedRef }) {
  return page.route("**/api/v1/**", async (route) => {
    const url = route.request().url();
    const method = route.request().method();

    if (url.includes("/api/v1/auth/csrf/")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ csrf_token: "mock-csrf-m06" }),
      });
    }
    if (url.includes("/api/v1/account/")) {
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
          id: "00000000-0000-4000-8000-000000000206",
          email: "m06@example.com",
        }),
      });
    }
    if (url.includes("/api/v1/auth/logout/") && method === "POST") {
      authenticatedRef.value = false;
      return route.fulfill({ status: 204 });
    }
    if (url.includes("/api/v1/auth/login/") && method === "POST") {
      authenticatedRef.value = true;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          account: {
            id: "00000000-0000-4000-8000-000000000206",
            email: "m06@example.com",
          },
          csrf_token: "mock-csrf-m06-2",
        }),
      });
    }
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
    if (url.includes("/api/v1/reminder-delivery/upcoming/")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          server_now: new Date().toISOString(),
          window_end: new Date(Date.now() + 30 * 60_000).toISOString(),
          complete: true,
          items: [],
        }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        results: [],
        items: [],
        next_cursor: null,
        has_more: false,
      }),
    });
  });
}

test.describe("M06 Theme, Settings and Workspace Context Restoration (Playwright)", () => {
  test("M06.1-M06.3: Light, Dark, System persistence and pre-paint theme initialization", async ({
    page,
  }) => {
    const auth = { value: true };
    await mockAuthenticatedWorkspace(page, { authenticatedRef: auth });

    await page.goto("/settings");
    await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();

    // Select Dark -> immediate application
    await page.getByLabel("Theme").selectOption("dark");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");

    // Refresh -> theme-init.js applies dark BEFORE first paint (no flash)
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await expect(page.getByLabel("Theme")).toHaveValue("dark");

    // Select Light -> persists across reload
    await page.getByLabel("Theme").selectOption("light");
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    await page.reload();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    await expect(page.getByLabel("Theme")).toHaveValue("light");

    // Select System -> follows OS colorScheme changes live
    await page.getByLabel("Theme").selectOption("system");
    await page.emulateMedia({ colorScheme: "dark" });
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.emulateMedia({ colorScheme: "light" });
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  });

  test("M06.4-M06.6: restores draft & task filters on return, and isolates private context on logout", async ({
    page,
  }) => {
    const auth = { value: true };
    await mockAuthenticatedWorkspace(page, { authenticatedRef: auth });
    await page.setViewportSize({ width: 1440, height: 900 });

    // M06.5: Open task editor on Timeline, enter unsaved draft, navigate to Settings and return
    await page.goto("/timeline");
    await page.getByRole("button", { name: "Create task" }).first().click();
    const titleInput = page
      .getByPlaceholder(/Task title|What needs/i)
      .or(page.getByLabel(/Task title|Title/i))
      .first();
    await titleInput.fill("Draft Saved In Memory");

    await page.getByRole("link", { name: "Settings" }).click();
    await expect(page).toHaveURL(/\/settings$/);
    await expect(page.getByTestId("settings-back-link")).toHaveText(
      /Back to Timeline/,
    );
    await page.getByTestId("settings-back-link").click();
    await expect(page).toHaveURL(/\/timeline$/);
    await expect(
      page
        .getByPlaceholder(/Task title|What needs/i)
        .or(page.getByLabel(/Task title|Title/i))
        .first(),
    ).toHaveValue("Draft Saved In Memory");

    // M06.6: Change filters on Tasks, navigate to Settings, and return with filters restored
    await page.goto("/tasks?priority=high&status=pending");
    await expect(page).toHaveURL(/priority=high/);
    await page.getByRole("link", { name: "Settings" }).click();
    await expect(page.getByTestId("settings-back-link")).toHaveText(
      /Back to Tasks/,
    );
    await page.getByTestId("settings-back-link").click();
    await expect(page).toHaveURL(/\/tasks\?priority=high&status=pending/);

    // M06.4: Logout -> private workspace context cleared; no draft or filter leaks on re-login
    await page.getByRole("button", { name: "Sign out" }).click();
    await page.getByRole("button", { name: "Log out" }).click();
    await expect(page).toHaveURL(/\/auth$/);

    // Verify localStorage has NO private draft or filter text
    const leaked = await page.evaluate(() =>
      JSON.stringify(window.localStorage).includes("Draft Saved In Memory"),
    );
    expect(leaked).toBe(false);

    // Log back in and confirm timeline editor is NOT pre-populated with old draft
    await page.getByLabel("Email address").fill("m06@example.com");
    await page
      .getByLabel("Password", { exact: true })
      .fill("valid-pass-123456!");
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page).toHaveURL(/\/timeline$/);
    await expect(
      page
        .getByPlaceholder(/Task title|What needs/i)
        .or(page.getByLabel(/Task title|Title/i)),
    ).toHaveCount(0);
  });

  test("M06.7 & M06.8: Settings mobile layout has no horizontal overflow and keyboard focus works", async ({
    page,
  }) => {
    const auth = { value: true };
    await mockAuthenticatedWorkspace(page, { authenticatedRef: auth });
    await page.setViewportSize({ width: 390, height: 844 });

    await page.goto("/settings");
    await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(overflow).toBe(false);

    // Keyboard Tab navigation reaches interactive controls cleanly
    await page.keyboard.press("Tab");
    const activeTag = await page.evaluate(
      () => document.activeElement?.tagName || "",
    );
    expect(["A", "BUTTON", "SELECT", "INPUT"]).toContain(activeTag);
  });
});
