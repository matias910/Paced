import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (R02): create recurring series with live Figma preview", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `r02-e2e-${uniqueSuffix}@example.com`;
  const password = "r02-browser-recurrence-pass-2026!";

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

  // Open Figma task editor and configure an All-day monthly recurring series on Jan 31
  await page.getByRole("button", { name: "Create task" }).click();
  const editor = page.getByRole("dialog", { name: "Create task" });
  await editor.getByLabel("Title").fill("Month-end close");
  await editor.getByRole("button", { name: "All day" }).click();
  await editor.getByLabel("Date").fill("2027-01-31");

  // Open Figma RecurrenceSelector
  await editor.getByRole("button", { name: /Does not repeat/i }).click();
  const repeatRegion = editor.getByRole("region", {
    name: "Repeat configuration",
  });
  await expect(repeatRegion).toBeVisible();
  await repeatRegion.getByLabel("Frequency").selectOption("monthly");
  await repeatRegion.getByLabel("Ends").selectOption("count");
  await repeatRegion.getByLabel("Occurrence count").fill("4");

  // Live bounded preview from real backend API should show clamped dates
  const previewList = repeatRegion.getByRole("list", {
    name: "Recurrence preview dates",
  });
  await expect(previewList.getByText("2027-01-31")).toBeVisible();
  await expect(previewList.getByText("2027-02-28")).toBeVisible();
  await expect(previewList.getByText("Clamped").first()).toBeVisible();

  // Apply recurrence and create series
  await repeatRegion.getByRole("button", { name: "Apply" }).click();
  await expect(
    editor.getByRole("button", { name: /Every month, 4 times/i }),
  ).toBeVisible();
  await editor.getByRole("button", { name: "Create task" }).click();

  // Recurring series appears in Tasks list with Repeats indicator
  const tasksList = page.getByRole("list", { name: "Tasks list" });
  await expect(tasksList.getByText("Month-end close")).toBeVisible();
  await expect(tasksList.getByText("Repeats")).toBeVisible();

  // Reload to verify real PostgreSQL persistence
  await page.reload();
  await expect(tasksList.getByText("Month-end close")).toBeVisible();
  await expect(tasksList.getByText("Repeats")).toBeVisible();
});
