import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (R06): commit scoped This edit and structural All edit with warning confirmation", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `r06-e2e-${uniqueSuffix}@example.com`;
  const password = "r06-browser-edits-pass-2026!";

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
  await createEditor.getByLabel("Title").fill("Design review");
  await createEditor.getByRole("button", { name: "All day" }).click();
  await createEditor.getByLabel("Date").fill("2027-08-01");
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
      .getByText("2027-08-01"),
  ).toBeVisible();
  await repeatRegion.getByRole("button", { name: "Apply" }).click();
  await createEditor.getByRole("button", { name: "Create task" }).click();

  const tasksList = page.getByRole("list", { name: "Tasks list" });
  await expect(tasksList.getByText("Design review")).toBeVisible();

  // 2. Edit title on "This task" -> commits immediately and updates row!
  await tasksList
    .getByRole("button", { name: /Design review/i })
    .last()
    .click();
  await page
    .getByRole("dialog", { name: "Design review" })
    .getByRole("button", { name: "Edit" })
    .click();
  const editEditor = page.getByRole("dialog", { name: "Edit task" });
  await editEditor.getByLabel("Title").fill("Special design review");
  await editEditor.getByRole("button", { name: "Save changes" }).click();

  const scopeDialog = page.getByRole("dialog", { name: "Edit repeating task" });
  await expect(scopeDialog).toBeVisible();
  await scopeDialog.getByRole("button", { name: "Continue" }).click();
  await expect(tasksList.getByText("Special design review")).toBeVisible();

  // 3. Structural edit on "All tasks" (interval 1 -> 2) -> warning confirmation -> Confirm changes!
  await tasksList
    .getByRole("button", { name: /Special design review/i })
    .last()
    .click();
  await page
    .getByRole("dialog", { name: "Special design review" })
    .getByRole("button", { name: "Edit" })
    .click();
  const editEditor2 = page.getByRole("dialog", { name: "Edit task" });
  await editEditor2.getByRole("button", { name: /Every day/i }).click();
  const editRepeat = editEditor2.getByRole("region", {
    name: "Repeat configuration",
  });
  await editRepeat.getByLabel("Repeat every").fill("2");
  await expect(
    editRepeat
      .getByRole("list", { name: "Recurrence preview dates" })
      .getByText("2027-08-03"),
  ).toBeVisible();
  await editRepeat.getByRole("button", { name: "Apply" }).click();
  await editEditor2.getByRole("button", { name: "Save changes" }).click();

  const scopeDialog2 = page.getByRole("dialog", {
    name: "Edit repeating task",
  });
  await scopeDialog2.getByText("All tasks").click();
  await scopeDialog2.getByRole("button", { name: "Continue" }).click();
  await expect(
    scopeDialog2.getByText("Review impact before continuing"),
  ).toBeVisible();
  await scopeDialog2.getByRole("button", { name: "Confirm changes" }).click();

  // Reload and confirm persisted structural change
  await page.reload();
  await tasksList
    .getByRole("button", { name: /Special design review/i })
    .last()
    .click();
  await expect(
    page
      .getByRole("dialog", { name: "Special design review" })
      .getByText(/Every 2 days/i),
  ).toBeVisible();
});
