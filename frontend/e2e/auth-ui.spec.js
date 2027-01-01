import { expect, test } from "@playwright/test";

test("Figma auth UI flows, 2-step sign up, themes, and responsive layout (mocked API)", async ({
  page,
}) => {
  let authenticated = false;

  await page.route("**/api/v1/**", async (route) => {
    const url = route.request().url();
    const method = route.request().method();

    if (url.endsWith("/api/v1/auth/csrf/") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ csrf_token: "mock-csrf-token" }),
      });
    }
    if (url.endsWith("/api/v1/account/") && method === "GET") {
      if (authenticated) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            id: "00000000-0000-4000-8000-000000000001",
            email: "matias@example.com",
          }),
        });
      }
      return route.fulfill({
        status: 403,
        contentType: "application/json",
        body: JSON.stringify({
          code: "AUTHENTICATION_REQUIRED",
          message: "Authentication is required.",
        }),
      });
    }
    if (url.endsWith("/api/v1/auth/register/") && method === "POST") {
      authenticated = true;
      return route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          account: {
            id: "00000000-0000-4000-8000-000000000001",
            email: "matias@example.com",
          },
          csrf_token: "mock-csrf-rotated",
        }),
      });
    }
    if (url.endsWith("/api/v1/auth/logout/") && method === "POST") {
      authenticated = false;
      return route.fulfill({ status: 204 });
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
    if (url.includes("/api/v1/")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          results: [],
          items: [],
          complete: true,
          server_now: new Date().toISOString(),
        }),
      });
    }
    return route.abort();
  });

  // Desktop viewport: split brand preview + login form
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/timeline");
  await expect(page).toHaveURL(/\/auth$/);
  await expect(
    page.getByRole("heading", { name: "Welcome back.", level: 1 }),
  ).toBeVisible();
  await expect(
    page.getByText("Make time for what really matters."),
  ).toBeVisible();

  // Interactive preview card works
  await page.getByRole("tab", { name: /Wed\s*9/i }).click();
  await expect(page.getByText("December 9")).toBeVisible();

  // Theme switcher toggles dark & light
  await page.getByRole("button", { name: "Dark" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Light" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");

  // 2-step Sign Up flow
  await page.getByRole("button", { name: "Create an account" }).click();
  await expect(
    page.getByRole("heading", { name: "Find your pace.", level: 1 }),
  ).toBeVisible();
  await page.getByLabel("Email address").fill("matias@example.com");
  await page.getByRole("button", { name: "Continue" }).click();

  await expect(
    page.getByRole("heading", { name: "Make it yours.", level: 1 }),
  ).toBeVisible();
  await page
    .getByLabel("Password", { exact: true })
    .fill("valid-long-password-123!");
  await page
    .getByLabel("Confirm password", { exact: true })
    .fill("valid-long-password-123!");
  await page.getByRole("button", { name: "Create account" }).click();

  await expect(page).toHaveURL(/\/timeline$/);

  // Sign out returns to /auth (confirms LogoutConfirmModal)
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/auth$/);

  // Mobile viewport: no horizontal overflow and single-column centered form
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("heading", { name: "Welcome back.", level: 1 }),
  ).toBeVisible();
  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  );
  expect(hasHorizontalOverflow).toBe(false);
});
