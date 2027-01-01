import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SCREENSHOT_DIR = path.resolve(
  __dirname,
  "../../docs/verification/screenshots/m07",
);

test.describe("M07 Public Landing Page & Responsive Verification (Playwright)", () => {
  test.beforeAll(() => {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  });

  test("M07.1-M07.8: public landing renders logged out, responsive viewports, themes, auth transition, reduced motion, and screenshots", async ({
    page,
  }) => {
    let authenticated = false;

    await page.route("**/api/v1/**", async (route) => {
      const url = route.request().url();
      const method = route.request().method();

      if (url.includes("/api/v1/auth/csrf/")) {
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({ csrf_token: "mock-csrf-m07" }),
        });
      }
      if (url.includes("/api/v1/account/")) {
        if (!authenticated) {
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
            id: "00000000-0000-4000-8000-000000000207",
            email: "m07-private@example.com",
          }),
        });
      }
      if (url.includes("/api/v1/auth/login/") && method === "POST") {
        authenticated = true;
        return route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            account: {
              id: "00000000-0000-4000-8000-000000000207",
              email: "m07-private@example.com",
            },
            csrf_token: "mock-csrf-m07-2",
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
    });

    // M07.1 & M07.2: Desktop 1440x900 Light + Dark
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");

    await expect(
      page.getByRole("heading", {
        name: "Make time for what really matters.",
        level: 1,
      }),
    ).toBeVisible();

    // M07.8: Demo contains zero real account information
    const bodyText = await page.locator("body").innerText();
    expect(bodyText).not.toContain("m07-private@example.com");

    // Interactive demo tabs work without auth
    await page.getByRole("tab", { name: "Tasks" }).click();
    await expect(page.getByText("Book annual dental checkup")).toBeVisible();
    await page.getByRole("tab", { name: "Timeline" }).click();

    await page.getByRole("button", { name: "Light" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "landing-desktop-light.png"),
      fullPage: true,
    });

    // M07.5: Switch to Dark palette
    await page.getByRole("button", { name: "Dark" }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "landing-desktop-dark.png"),
      fullPage: true,
    });

    // M07.3: Tablet 834x1194
    await page.setViewportSize({ width: 834, height: 1194 });
    const tabletOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(tabletOverflow).toBe(false);
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "landing-tablet-dark.png"),
      fullPage: true,
    });

    // M07.4: Mobile 390x844 — zero horizontal overflow
    await page.getByRole("button", { name: "Light" }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(mobileOverflow).toBe(false);
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, "landing-mobile-light.png"),
      fullPage: true,
    });

    // M07.6 & M07.7: Navigate to sign-in and log in -> lands on /timeline
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByRole("link", { name: "Sign in" }).click();
    await expect(page).toHaveURL(/\/auth$/);
    await page.getByLabel("Email address").fill("m07-private@example.com");
    await page
      .getByLabel("Password", { exact: true })
      .fill("valid-pass-123456!");
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page).toHaveURL(/\/timeline$/);
  });
});
