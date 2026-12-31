import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (T01): create & list categories in Tasks workspace", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `t01-e2e-${uniqueSuffix}@example.com`;
  const password = "t01-browser-category-pass-2026!";

  // Register a fresh account
  await page.goto("/auth");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/timeline$/);

  // Navigate to Tasks workspace and open inline Categories panel
  await page.getByRole("link", { name: "Tasks" }).click();
  await expect(page).toHaveURL(/\/tasks$/);
  await page.getByRole("button", { name: "Categories" }).click();
  await expect(page.getByText("No categories yet")).toBeVisible();

  // Create two categories out of alphabetical order
  await page.getByLabel("Category name").fill("Zebra Projects");
  await page.getByRole("button", { name: "Add category" }).click();
  await expect(
    page
      .getByRole("list", { name: "Owned categories" })
      .getByText("Zebra Projects"),
  ).toBeVisible();

  await page.getByLabel("Category name").fill("Alpha Focus");
  await page.getByRole("button", { name: "Add category" }).click();
  await expect(
    page
      .getByRole("list", { name: "Owned categories" })
      .getByText("Alpha Focus"),
  ).toBeVisible();

  // Verify deterministic case-insensitive alphabetical ordering
  const items = page
    .getByRole("list", { name: "Owned categories" })
    .locator("li");
  await expect(items).toHaveCount(2);
  await expect(items.nth(0)).toContainText("Alpha Focus");
  await expect(items.nth(1)).toContainText("Zebra Projects");

  // Duplicate case-insensitive name surfaces server validation error
  await page.getByLabel("Category name").fill("alpha focus");
  await page.getByRole("button", { name: "Add category" }).click();
  await expect(
    page.getByText(/category with this name already exists/i),
  ).toBeVisible();

  // Reloading /tasks persists categories from real PostgreSQL
  await page.reload();
  await page.getByRole("button", { name: "Categories" }).click();
  await expect(items).toHaveCount(2);
  await expect(items.nth(0)).toContainText("Alpha Focus");

  // Verify no separate /categories route exists (redirects to workspace)
  await page.goto("/categories");
  await expect(page).not.toHaveURL(/\/categories$/);
});
