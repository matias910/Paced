import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (T02): rename and delete categories", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `t02-e2e-${uniqueSuffix}@example.com`;
  const password = "t02-browser-category-pass-2026!";

  await page.goto("/auth");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/timeline$/);

  await page.getByRole("link", { name: "Tasks" }).click();
  await expect(page).toHaveURL(/\/tasks$/);
  await page.getByRole("button", { name: "Categories" }).click();

  // Create category
  await page.getByLabel("Category name").fill("Errands");
  await page.getByRole("button", { name: "Add category" }).click();
  const list = page.getByRole("list", { name: "Owned categories" });
  await expect(list.getByText("Errands")).toBeVisible();

  // Rename category
  await page.getByRole("button", { name: "Rename" }).click();
  await page.getByLabel("New category name").fill("Home Chores");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(list.getByText("Home Chores")).toBeVisible();
  await expect(list.getByText("Errands")).not.toBeVisible();

  // Reload to confirm persistence in PostgreSQL
  await page.reload();
  await page.getByRole("button", { name: "Categories" }).click();
  await expect(list.getByText("Home Chores")).toBeVisible();

  // Delete with confirmation dialog
  await page.getByRole("button", { name: "Delete" }).click();
  const dialog = page.getByRole("dialog", { name: "Delete category?" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Delete category" }).click();

  await expect(page.getByText("No categories yet")).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "Categories" }).click();
  await expect(page.getByText("No categories yet")).toBeVisible();
});
