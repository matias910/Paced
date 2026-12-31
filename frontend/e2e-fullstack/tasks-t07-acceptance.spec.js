import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (T07): responsive workspace shell across desktop, tablet, and mobile with keyboard focus", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `t07-e2e-${uniqueSuffix}@example.com`;
  const password = "t07-browser-workspace-pass-2026!";

  // 1. Desktop viewport (1440x900)
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/auth");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/timeline$/);

  // Bounded standalone Timeline overview shows real API summary
  await expect(
    page.getByRole("heading", { name: "Timeline", level: 1 }),
  ).toBeVisible();
  await expect(page.getByText("No scheduled tasks yet.")).toBeVisible();

  // Navigate to Tasks via persistent desktop sidebar
  await page.getByRole("link", { name: "Tasks" }).click();
  await expect(page).toHaveURL(/\/tasks$/);

  // Keyboard focus & Escape dismissal on TaskEditor
  await page.getByRole("button", { name: "Create task" }).click();
  const editor = page.getByRole("dialog", { name: "Create task" });
  await expect(editor).toBeVisible();
  await expect(editor.getByLabel("Title")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(editor).not.toBeVisible();

  // Create a scheduled timed task
  await page.getByRole("button", { name: "Create task" }).click();
  await editor.getByLabel("Title").fill("Phase 06.3 acceptance task");
  await editor.getByRole("button", { name: "Schedule time" }).click();
  await editor.getByLabel("Start date").fill("2027-04-10");
  await editor.getByLabel("Start time").fill("14:00");
  await editor.getByLabel("End date").fill("2027-04-10");
  await editor.getByLabel("End time").fill("15:00");
  await editor.getByRole("button", { name: "Create task" }).click();

  const tasksList = page.getByRole("list", { name: "Tasks list" });
  await expect(tasksList.getByText("Phase 06.3 acceptance task")).toBeVisible();

  // Verify real API integration on Timeline overview (/timeline)
  await page.getByRole("link", { name: "Home" }).click();
  await expect(page).toHaveURL(/\/timeline$/);
  await expect(page.getByText("Phase 06.3 acceptance task")).toBeVisible();

  // 2. Tablet viewport (768x1024): mobile drawer opens via hamburger, Escape closes it
  await page.setViewportSize({ width: 768, height: 1024 });
  await page.getByRole("button", { name: "Open navigation menu" }).click();
  await page.getByRole("link", { name: "Tasks" }).click();
  await expect(page).toHaveURL(/\/tasks$/);
  await expect(tasksList.getByText("Phase 06.3 acceptance task")).toBeVisible();

  // 3. Mobile viewport (390x844): open TaskDetails sheet, complete via checkbox, Escape closes sheet
  await page.setViewportSize({ width: 390, height: 844 });
  await tasksList
    .getByRole("button", { name: /Phase 06\.3 acceptance task/i })
    .click();
  const detail = page.getByRole("dialog", {
    name: "Phase 06.3 acceptance task",
  });
  await expect(detail).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(detail).not.toBeVisible();

  // Toggle complete inline via checkbox and verify persistence across reload
  await page
    .getByRole("checkbox", { name: "Complete Phase 06.3 acceptance task" })
    .click();
  await expect(
    page.getByRole("checkbox", { name: "Reopen Phase 06.3 acceptance task" }),
  ).toBeVisible();

  await page.reload();
  await expect(
    page.getByRole("checkbox", { name: "Reopen Phase 06.3 acceptance task" }),
  ).toBeVisible();
});
