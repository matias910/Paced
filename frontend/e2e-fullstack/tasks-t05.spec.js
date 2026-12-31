import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (T05): category deletion detaches tasks and task deletion removes permanently", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `t05-e2e-${uniqueSuffix}@example.com`;
  const password = "t05-browser-delete-pass-2026!";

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

  // 1. Create a category and assign a new task to it
  await page.getByRole("button", { name: "Categories" }).click();
  await page.getByLabel("Category name").fill("Temporary");
  await page.getByRole("button", { name: "Add category" }).click();
  await expect(
    page.getByRole("list", { name: "Owned categories" }).getByText("Temporary"),
  ).toBeVisible();

  await page.getByRole("button", { name: "Create task" }).click();
  const editor = page.getByRole("dialog", { name: "Create task" });
  await editor.getByLabel("Title").fill("Survive category delete");
  await editor.getByLabel("Category").selectOption({ label: "Temporary" });
  await editor.getByRole("button", { name: "Create task" }).click();

  const tasksList = page.getByRole("list", { name: "Tasks list" });
  await expect(tasksList.getByText("Survive category delete")).toBeVisible();
  await expect(tasksList.getByText("Temporary")).toBeVisible();

  // 2. Delete the category -> task must remain visible and detach to "No category"
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  const catDialog = page.getByRole("dialog", { name: "Delete category?" });
  await expect(catDialog).toBeVisible();
  await catDialog.getByRole("button", { name: "Delete category" }).click();

  await expect(tasksList.getByText("Survive category delete")).toBeVisible();
  await expect(tasksList.getByText("No category")).toBeVisible();

  // Reload to verify real PostgreSQL persistence
  await page.reload();
  await expect(tasksList.getByText("Survive category delete")).toBeVisible();
  await expect(tasksList.getByText("No category")).toBeVisible();

  // 3. Open the task and hard-delete it with confirmation
  await tasksList
    .getByRole("button", { name: /Survive category delete/i })
    .click();
  const detail = page.getByRole("dialog", { name: "Survive category delete" });
  await detail.getByRole("button", { name: "Delete" }).click();

  const taskDelDialog = page.getByRole("dialog", { name: "Delete task?" });
  await expect(taskDelDialog).toBeVisible();
  await taskDelDialog.getByRole("button", { name: "Delete task" }).click();

  await expect(page.getByText("No tasks found")).toBeVisible();
  await page.reload();
  await expect(page.getByText("No tasks found")).toBeVisible();
});
