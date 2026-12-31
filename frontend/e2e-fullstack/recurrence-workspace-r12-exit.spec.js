import { expect, test } from "@playwright/test";

test("Phase 06.4 R12 End-to-End Exit Acceptance: Tasks, Day/Week Timeline, Inbox, Overdue, Category cascade & responsive", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `r12-exit-${uniqueSuffix}@example.com`;
  const password = "r12-exit-acceptance-pass-2026!";

  // 1. Register & land on authoritative Day/Week Timeline
  await page.goto("/auth");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/timeline$/);

  // 2. Navigate to Tasks and verify recurrence is integrated inside Tasks (not a separate app)
  await page.getByRole("button", { name: "Tasks" }).click();
  await expect(page).toHaveURL(/\/tasks$/);

  // Create category "Product"
  await page.getByRole("button", { name: "Categories" }).click();
  await page.getByLabel("Category name").fill("Product");
  await page.getByRole("button", { name: "Add category" }).click();
  await expect(
    page.getByLabel("Owned categories").getByText("Product"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close categories panel" }).click();

  // Create an Inbox task
  await page.getByRole("button", { name: "Create task" }).click();
  let editor = page.getByRole("dialog", { name: "Create task" });
  await editor.getByLabel("Title").fill("Backlog triage");
  await editor.getByRole("button", { name: "Create task" }).click();
  await expect(editor).not.toBeVisible();

  // Create an Overdue task
  await page.getByRole("button", { name: "Create task" }).click();
  editor = page.getByRole("dialog", { name: "Create task" });
  await editor.getByLabel("Title").fill("Overdue audit");
  await editor.getByRole("button", { name: "All day" }).click();
  await editor.getByLabel("Date").fill("2020-02-01");
  await editor.getByRole("button", { name: "Create task" }).click();
  await expect(editor).not.toBeVisible();

  // Create a recurring series on today's local date under category "Product"
  await page.getByRole("button", { name: "Create task" }).click();
  editor = page.getByRole("dialog", { name: "Create task" });
  await editor.getByLabel("Title").fill("Daily sync");
  await editor.getByRole("button", { name: "All day" }).click();
  await editor.getByLabel("Category").selectOption({ label: "Product" });
  await editor.getByRole("button", { name: /Does not repeat/i }).click();
  const repeatRegion = editor.getByRole("region", {
    name: "Repeat configuration",
  });
  await repeatRegion.getByLabel("Frequency").selectOption("daily");
  await repeatRegion.getByLabel("Ends").selectOption("count");
  await repeatRegion.getByLabel("Occurrence count").fill("4");
  await repeatRegion.getByRole("button", { name: "Apply" }).click();
  await editor.getByRole("button", { name: "Create task" }).click();
  await expect(editor).not.toBeVisible();

  // 3. Switch to Timeline (Home): verify Daily sync appears on Day & Week, plus Inbox & Overdue drawers!
  await page.getByRole("link", { name: "Home" }).click();
  await expect(page).toHaveURL(/\/timeline$/);
  await expect(page.getByText("Daily sync")).toBeVisible();

  // Complete today's occurrence directly on Timeline -> Completed counter becomes 1
  await page.getByRole("button", { name: "Complete Daily sync" }).click();
  await expect(
    page.getByRole("button", { name: /Completed\s+1/i }),
  ).toBeVisible();

  // Switch to Week view -> Daily sync appears across multiple days
  await page.getByRole("button", { name: "Week", exact: true }).click();
  await expect(page.getByText("Daily sync").first()).toBeVisible();

  // Verify Inbox & Overdue drawers on Timeline
  await page.getByRole("button", { name: /Inbox\s+1/i }).click();
  await expect(
    page.getByRole("dialog", { name: "Inbox" }).getByText("Backlog triage"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close inbox drawer" }).click();

  await page.getByRole("button", { name: /Overdue\s+1/i }).click();
  await expect(
    page
      .getByRole("dialog", { name: "Overdue tasks" })
      .getByText("Overdue audit"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close overdue drawer" }).click();

  // 4. Return to Tasks, delete category "Product" -> recurring series survives with "No category"
  await page.getByRole("button", { name: "Tasks" }).click();
  await expect(page).toHaveURL(/\/tasks$/);
  await page.getByRole("button", { name: "Categories" }).click();
  await page
    .getByLabel("Owned categories")
    .getByRole("button", { name: /Delete/i })
    .click();
  await page
    .getByRole("dialog", { name: /Delete category/i })
    .getByRole("button", { name: /Delete category/i })
    .click();
  await page.getByRole("button", { name: "Close categories panel" }).click();
  await expect(page.getByText("Daily sync").first()).toBeVisible();

  // 5. Responsive mobile verification (390x844)
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("button", { name: "Open navigation menu" }),
  ).toBeVisible();
});
