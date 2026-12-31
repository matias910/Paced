import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (T06): complete, reopen, duplicate + cancel, and duplicate + save", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `t06-e2e-${uniqueSuffix}@example.com`;
  const password = "t06-browser-lifecycle-pass-2026!";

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

  // 1. Create an all-day task
  await page.getByRole("button", { name: "Create task" }).click();
  const createEditor = page.getByRole("dialog", { name: "Create task" });
  await createEditor.getByLabel("Title").fill("Weekly review");
  await createEditor.getByRole("button", { name: "All day" }).click();
  await createEditor.getByLabel("Date").fill("2027-02-01");
  await createEditor.getByLabel("Description").fill("Review weekly metrics");
  await createEditor.getByRole("button", { name: "Create task" }).click();

  const tasksList = page.getByRole("list", { name: "Tasks list" });
  await expect(tasksList.getByText("Weekly review")).toBeVisible();

  // 2. Complete task from TaskDetails -> schedule preserved, status becomes Completed
  await tasksList
    .getByRole("button", { name: /Weekly review/i })
    .last()
    .click();
  const detail = page.getByRole("dialog", { name: "Weekly review" });
  await detail.getByRole("button", { name: "Complete" }).click();
  await expect(detail.getByText("Completed")).toBeVisible();
  await expect(detail.getByText("All day · 2027-02-01")).toBeVisible();

  // 3. Reopen task -> status returns to Pending, schedule still preserved
  await detail.getByRole("button", { name: "Reopen" }).click();
  await expect(detail.getByText("Pending")).toBeVisible();
  await expect(detail.getByText("All day · 2027-02-01")).toBeVisible();

  // Complete again before duplicating to verify duplicate resets status to Pending
  await detail.getByRole("button", { name: "Complete" }).click();
  await expect(detail.getByText("Completed")).toBeVisible();

  // 4. Duplicate -> Cancel must NOT create a second task
  await detail.getByRole("button", { name: "Duplicate" }).click();
  const dupCancelEditor = page.getByRole("dialog", { name: "Duplicate task" });
  await expect(dupCancelEditor).toBeVisible();
  await expect(dupCancelEditor.getByLabel("Title")).toHaveValue(
    "Weekly review",
  );
  await dupCancelEditor.getByRole("button", { name: "Cancel" }).click();
  await expect(tasksList.locator("li")).toHaveCount(1);

  // 5. Duplicate -> edit title -> Save creates independent Pending task
  await tasksList
    .getByRole("button", { name: /Weekly review/i })
    .last()
    .click();
  await page
    .getByRole("dialog", { name: "Weekly review" })
    .getByRole("button", { name: "Duplicate" })
    .click();
  const dupSaveEditor = page.getByRole("dialog", { name: "Duplicate task" });
  await dupSaveEditor.getByLabel("Title").fill("Weekly review copy");
  await dupSaveEditor.getByRole("button", { name: "Create task" }).click();

  await expect(tasksList.locator("li")).toHaveCount(2);
  await expect(tasksList.getByText("Weekly review copy")).toBeVisible();
  await expect(
    page.getByText(/2 tasks · 1 completed · 0 overdue · 1 pending/),
  ).toBeVisible();

  // Reload to prove real PostgreSQL persistence & original task untouched
  await page.reload();
  await expect(tasksList.locator("li")).toHaveCount(2);
  await expect(
    page.getByText(/2 tasks · 1 completed · 0 overdue · 1 pending/),
  ).toBeVisible();
});
