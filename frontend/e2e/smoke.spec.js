import { expect, test } from "@playwright/test";

test("built shell loads in Chromium", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveTitle("Paced");
  await expect(
    page.getByRole("heading", { name: "Paced", level: 1 }),
  ).toBeVisible();
});
