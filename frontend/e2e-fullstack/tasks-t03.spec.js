import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (T03): create and open unscheduled task in Inbox", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `t03-e2e-${uniqueSuffix}@example.com`;
  const password = "t03-browser-task-pass-2026!";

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
  await expect(page.getByText("No tasks found")).toBeVisible();

  // Create a category first so we can assign it to the task
  await page.getByRole("button", { name: "Categories" }).click();
  await page.getByLabel("Category name").fill("Product");
  await page.getByRole("button", { name: "Add category" }).click();
  await expect(
    page.getByRole("list", { name: "Owned categories" }).getByText("Product"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Categories" }).click();

  // Open floating TaskEditor and create an unscheduled task
  await page.getByRole("button", { name: "Create task" }).click();
  const editor = page.getByRole("dialog", { name: "Create task" });
  await expect(editor).toBeVisible();

  await editor.getByLabel("Title").fill("Ship T03 Inbox");
  await editor
    .getByLabel("Description")
    .fill("Verify real PostgreSQL persistence and detail view.");
  await editor.getByLabel("Category").selectOption({ label: "Product" });
  await editor.getByRole("button", { name: "More properties" }).click();
  await editor.getByRole("button", { name: "Priority: High" }).click();
  await editor.getByRole("button", { name: "Effort: Medium" }).click();
  await editor.getByRole("button", { name: "Create task" }).click();

  // Task appears in Tasks list and Inbox view
  const taskItem = page.getByRole("button", { name: /Ship T03 Inbox/i });
  await expect(taskItem).toBeVisible();

  // Reload to prove persistence in PostgreSQL
  await page.reload();
  await expect(taskItem).toBeVisible();

  // Click task to open authoritative GET /api/v1/tasks/{id}/ detail panel
  await taskItem.click();
  const detail = page.getByRole("dialog", { name: "Ship T03 Inbox" });
  await expect(detail).toBeVisible();
  await expect(
    detail.getByText("Verify real PostgreSQL persistence and detail view."),
  ).toBeVisible();
  await expect(detail.getByText("Unscheduled (Inbox)")).toBeVisible();
  await expect(detail.getByText("Product")).toBeVisible();
  await detail.getByRole("button", { name: "Close", exact: true }).click();
  await expect(detail).not.toBeVisible();
});
