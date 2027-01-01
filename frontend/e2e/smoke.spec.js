import { expect, test } from "@playwright/test";

test("built shell loads in Chromium", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", {
      name: "Make time for what really matters.",
      level: 1,
    }),
  ).toBeVisible();
});
