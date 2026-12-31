import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (R05): recurring edit options, Figma scope dialog, and impact warning preview", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `r05-e2e-${uniqueSuffix}@example.com`;
  const password = "r05-browser-plan-pass-2026!";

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

  // 1. Create a daily recurring series
  await page.getByRole("button", { name: "Create task" }).click();
  const createEditor = page.getByRole("dialog", { name: "Create task" });
  await createEditor.getByLabel("Title").fill("Team sync");
  await createEditor.getByRole("button", { name: "All day" }).click();
  await createEditor.getByLabel("Date").fill("2027-07-01");
  await createEditor.getByRole("button", { name: /Does not repeat/i }).click();
  const repeatRegion = createEditor.getByRole("region", {
    name: "Repeat configuration",
  });
  await repeatRegion.getByLabel("Frequency").selectOption("daily");
  await repeatRegion.getByLabel("Ends").selectOption("count");
  await repeatRegion.getByLabel("Occurrence count").fill("5");
  await expect(
    repeatRegion
      .getByRole("list", { name: "Recurrence preview dates" })
      .getByText("2027-07-01"),
  ).toBeVisible();
  await repeatRegion.getByRole("button", { name: "Apply" }).click();
  await createEditor.getByRole("button", { name: "Create task" }).click();

  // 2. Open details and click Edit
  const tasksList = page.getByRole("list", { name: "Tasks list" });
  await tasksList
    .getByRole("button", { name: /Team sync/i })
    .last()
    .click();
  const detail = page.getByRole("dialog", { name: "Team sync" });
  await detail.getByRole("button", { name: "Edit" }).click();

  // 3. Change recurrence rule (interval 1 -> 2) and click Save changes
  const editEditor = page.getByRole("dialog", { name: "Edit task" });
  await editEditor.getByRole("button", { name: /Every day/i }).click();
  const editRepeat = editEditor.getByRole("region", {
    name: "Repeat configuration",
  });
  await editRepeat.getByLabel("Repeat every").fill("2");
  await expect(
    editRepeat
      .getByRole("list", { name: "Recurrence preview dates" })
      .getByText("2027-07-03"),
  ).toBeVisible();
  await editRepeat.getByRole("button", { name: "Apply" }).click();
  await editEditor.getByRole("button", { name: "Save changes" }).click();

  // 4. Figma RecurrenceScopeDialog opens: "This task" disabled, select "All tasks", click Continue
  const scopeDialog = page.getByRole("dialog", { name: "Edit repeating task" });
  await expect(scopeDialog).toBeVisible();
  await expect(
    scopeDialog.getByText(/cannot be applied to a single occurrence/i),
  ).toBeVisible();
  await scopeDialog.getByText("All tasks").click();
  await scopeDialog.getByRole("button", { name: "Continue" }).click();

  // 5. Impact warning panel appears with structural replacement warning
  await expect(
    scopeDialog.getByText("Review impact before continuing"),
  ).toBeVisible();
  await expect(
    scopeDialog
      .getByRole("list", { name: "Impact warnings" })
      .getByText(/replaces future occurrences/i),
  ).toBeVisible();
});
