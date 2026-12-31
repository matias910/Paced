import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (T04): create and edit timed, all-day, and unscheduled tasks", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `t04-e2e-${uniqueSuffix}@example.com`;
  const password = "t04-browser-schedule-pass-2026!";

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

  // 1. Create a Timed task with custom 15m reminder
  await page.getByRole("button", { name: "Create task" }).click();
  const createDialog = page.getByRole("dialog", { name: "Create task" });
  await createDialog.getByLabel("Title").fill("Design review");
  await createDialog.getByRole("button", { name: "Schedule time" }).click();
  await createDialog.getByLabel("Start date").fill("2026-12-31");
  await createDialog.getByLabel("Start time").fill("10:00");
  await createDialog.getByLabel("End date").fill("2026-12-31");
  await createDialog.getByLabel("End time").fill("11:30");
  await createDialog
    .getByLabel("Reminder", { exact: true })
    .selectOption("custom");
  await createDialog.getByLabel("Remind me").selectOption("15");
  await createDialog.getByRole("button", { name: "Create task" }).click();

  const tasksList = page.getByRole("list", { name: "Tasks list" });
  await expect(tasksList.getByText("Design review")).toBeVisible();

  // 2. Open task detail and edit: switch Timed -> All-day with 09:00 reminder
  await tasksList.getByRole("button", { name: /Design review/i }).click();
  const detail = page.getByRole("dialog", { name: "Design review" });
  await expect(detail.getByText("15 minutes before")).toBeVisible();
  await detail.getByRole("button", { name: "Edit", exact: true }).click();

  const editDialog = page.getByRole("dialog", { name: "Edit task" });
  await editDialog.getByLabel("Title").fill("All-day planning");
  await editDialog.getByLabel("All day").check();
  await editDialog.getByLabel("Date").fill("2027-01-05");
  await editDialog
    .getByLabel("Reminder", { exact: true })
    .selectOption("custom");
  await editDialog.getByLabel("Reminder time").fill("09:00");
  await editDialog.getByRole("button", { name: "Save changes" }).click();

  await expect(tasksList.getByText("All-day planning")).toBeVisible();
  await expect(tasksList.getByText(/All day · 2027-01-05/)).toBeVisible();

  // Reload to verify persistence in PostgreSQL
  await page.reload();
  await expect(tasksList.getByText("All-day planning")).toBeVisible();

  // 3. Edit task again: switch All-day -> Unscheduled (Move to Inbox!)
  await tasksList.getByRole("button", { name: /All-day planning/i }).click();
  const detail2 = page.getByRole("dialog", { name: "All-day planning" });
  await expect(detail2.getByText("On the day at 09:00")).toBeVisible();
  await detail2.getByRole("button", { name: "Edit", exact: true }).click();

  const editDialog2 = page.getByRole("dialog", { name: "Edit task" });
  await editDialog2.getByRole("button", { name: "Move to Inbox" }).click();
  await editDialog2.getByRole("button", { name: "Save changes" }).click();

  // Verify it appears in Inbox view
  await page.getByRole("button", { name: /Inbox/i }).click();
  const inboxList = page.getByRole("list", { name: "Inbox tasks" });
  await expect(inboxList.getByText("All-day planning")).toBeVisible();
});
