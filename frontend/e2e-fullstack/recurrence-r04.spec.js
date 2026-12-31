import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (R04): complete, reopen, and duplicate individual recurring occurrence", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `r04-e2e-${uniqueSuffix}@example.com`;
  const password = "r04-browser-occurrence-pass-2026!";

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

  // 1. Create a daily recurring series (3 occurrences) starting 2027-06-01
  await page.getByRole("button", { name: "Create task" }).click();
  const createEditor = page.getByRole("dialog", { name: "Create task" });
  await createEditor.getByLabel("Title").fill("Morning meditation");
  await createEditor.getByRole("button", { name: "All day" }).click();
  await createEditor.getByLabel("Date").fill("2027-06-01");
  await createEditor.getByRole("button", { name: /Does not repeat/i }).click();
  const repeatRegion = createEditor.getByRole("region", {
    name: "Repeat configuration",
  });
  await repeatRegion.getByLabel("Frequency").selectOption("daily");
  await repeatRegion.getByLabel("Ends").selectOption("count");
  await repeatRegion.getByLabel("Occurrence count").fill("3");
  await expect(
    repeatRegion
      .getByRole("list", { name: "Recurrence preview dates" })
      .getByText("2027-06-01"),
  ).toBeVisible();
  await repeatRegion.getByRole("button", { name: "Apply" }).click();
  await createEditor.getByRole("button", { name: "Create task" }).click();

  const tasksList = page.getByRole("list", { name: "Tasks list" });
  await expect(tasksList.getByText("Morning meditation")).toBeVisible();

  // 2. Open effective details for the occurrence
  await tasksList
    .getByRole("button", { name: /Morning meditation/i })
    .last()
    .click();
  const detail = page.getByRole("dialog", { name: "Morning meditation" });
  await expect(detail.getByText("All day · 2027-06-01")).toBeVisible();
  await expect(detail.getByText(/Every day, 3 times/i)).toBeVisible();
  await expect(detail.getByText("Pending")).toBeVisible();

  // 3. Complete THIS occurrence only -> becomes Completed and next slot (Jun 2) surfaces!
  await detail.getByRole("button", { name: "Complete" }).click();
  await expect(detail.getByText("Completed")).toBeVisible();
  await expect(tasksList.locator("li")).toHaveCount(2);
  await expect(tasksList.getByText("All day · 2027-06-02")).toBeVisible();

  // 4. Reopen THIS occurrence only -> returns to Pending
  await detail.getByRole("button", { name: "Reopen" }).click();
  await expect(detail.getByText("Pending")).toBeVisible();

  // 5. Duplicate occurrence -> creates independent standalone Pending task (recurrence off)
  await detail.getByRole("button", { name: "Duplicate" }).click();
  const dupEditor = page.getByRole("dialog", { name: "Duplicate task" });
  await expect(dupEditor.getByLabel("Title")).toHaveValue("Morning meditation");
  await dupEditor.getByLabel("Title").fill("Meditation standalone copy");
  await dupEditor.getByRole("button", { name: "Create task" }).click();

  await expect(tasksList.getByText("Meditation standalone copy")).toBeVisible();
  await expect(tasksList.getByText("Morning meditation")).toBeVisible();

  // Reload to confirm real PostgreSQL persistence
  await page.reload();
  await expect(tasksList.getByText("Meditation standalone copy")).toBeVisible();
  await expect(tasksList.getByText("Morning meditation")).toBeVisible();
});
