import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (R07): scoped delete, stop repeating, and Move to Inbox detach", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `r07-e2e-${uniqueSuffix}@example.com`;
  const password = "r07-browser-delete-pass-2026!";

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

  // Helper to create a daily series
  async function createSeries(title) {
    await page.getByRole("button", { name: "Create task" }).click();
    const editor = page.getByRole("dialog", { name: "Create task" });
    await editor.getByLabel("Title").fill(title);
    await editor.getByRole("button", { name: "All day" }).click();
    await editor.getByLabel("Date").fill("2027-09-01");
    await editor.getByRole("button", { name: /Does not repeat/i }).click();
    const repeatRegion = editor.getByRole("region", {
      name: "Repeat configuration",
    });
    await repeatRegion.getByLabel("Frequency").selectOption("daily");
    await repeatRegion.getByLabel("Ends").selectOption("count");
    await repeatRegion.getByLabel("Occurrence count").fill("4");
    await expect(
      repeatRegion
        .getByRole("list", { name: "Recurrence preview dates" })
        .getByText("2027-09-01"),
    ).toBeVisible();
    await repeatRegion.getByRole("button", { name: "Apply" }).click();
    await editor.getByRole("button", { name: "Create task" }).click();
  }

  const tasksList = page.getByRole("list", { name: "Tasks list" });

  // 1. Move to Inbox (detach) flow
  await createSeries("Weekly triage");
  await expect(tasksList.getByText("Weekly triage")).toBeVisible();

  await tasksList
    .getByRole("button", { name: /Weekly triage/i })
    .last()
    .click();
  await page
    .getByRole("dialog", { name: "Weekly triage" })
    .getByRole("button", { name: "Edit" })
    .click();
  const detachEditor = page.getByRole("dialog", { name: "Edit task" });
  await detachEditor.getByLabel("Title").fill("Detached triage");
  await detachEditor.getByRole("button", { name: "Move to Inbox" }).click();
  await detachEditor.getByRole("button", { name: "Save changes" }).click();

  // Verify detached task appears as Unscheduled (Inbox) and Inbox count updates to 1!
  await expect(tasksList.getByText("Detached triage")).toBeVisible();
  await expect(tasksList.getByText("Unscheduled (Inbox)")).toBeVisible();
  await expect(page.getByRole("button", { name: /Inbox\s+1/i })).toBeVisible();

  // 2. Stop repeating (Remove repeat) flow
  await createSeries("Morning walk");
  await expect(tasksList.getByText("Morning walk")).toBeVisible();

  await tasksList
    .getByRole("button", { name: /Morning walk/i })
    .last()
    .click();
  await page
    .getByRole("dialog", { name: "Morning walk" })
    .getByRole("button", { name: "Edit" })
    .click();
  const stopEditor = page.getByRole("dialog", { name: "Edit task" });
  await stopEditor.getByRole("button", { name: /Every day/i }).click();
  await stopEditor.getByRole("button", { name: "Remove repeat" }).click();
  await stopEditor.getByRole("button", { name: "Save changes" }).click();

  const stopDialog = page.getByRole("dialog", { name: "Stop repeating" });
  await expect(stopDialog).toBeVisible();
  await expect(
    stopDialog.getByText("Review impact before continuing"),
  ).toBeVisible();
  await stopDialog.getByRole("button", { name: "Stop repeating" }).click();
  await expect(stopDialog).not.toBeVisible();

  // 3. Scoped Delete ("All tasks") flow from TaskDetailModal
  await tasksList
    .getByRole("button", { name: /Morning walk/i })
    .last()
    .click();
  await page
    .getByRole("dialog", { name: "Morning walk" })
    .getByRole("button", { name: "Delete" })
    .click();

  const deleteDialog = page.getByRole("dialog", {
    name: "Delete repeating task",
  });
  await expect(deleteDialog).toBeVisible();
  await deleteDialog.getByText("All tasks").click();
  await deleteDialog.getByRole("button", { name: "Continue" }).click();
  await expect(
    deleteDialog.getByText("Review impact before continuing"),
  ).toBeVisible();
  await deleteDialog.getByRole("button", { name: "Delete" }).click();

  await expect(deleteDialog).not.toBeVisible();
  await expect(tasksList.getByText("Morning walk")).toHaveCount(0);
});
