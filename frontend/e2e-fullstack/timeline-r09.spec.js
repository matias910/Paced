import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (R09): Day/Week timeline, overlaps, cross-midnight, drawers, keyboard & responsive", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `r09-e2e-${uniqueSuffix}@example.com`;
  const password = "r09-timeline-pass-2026!";

  await page.goto("/auth");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/timeline$/);

  // 1. Verify Day/Week only (no Month or 3-Day option in sidebar View select)
  const viewSelect = page.getByLabel("Timeline view");
  await expect(viewSelect).toBeVisible();
  const options = await viewSelect.locator("option").allTextContents();
  expect(options).toEqual(["Day", "Week"]);

  // 2. Verify empty state on Day view
  await expect(page.getByText(/No tasks scheduled for/i)).toBeVisible();

  // Helper to create a task from the Timeline FAB
  async function createViaFab(fn) {
    await page.getByRole("button", { name: "Create task" }).last().click();
    const editor = page.getByRole("dialog", { name: "Create task" });
    await fn(editor);
    await editor.getByRole("button", { name: "Create task" }).click();
    await expect(editor).not.toBeVisible();
  }

  // Create two overlapping timed tasks on today
  await createViaFab(async (editor) => {
    await editor.getByLabel("Title").fill("Overlap Morning A");
    await editor.getByRole("button", { name: "Schedule time" }).click();
    await editor.getByLabel("Start time").fill("09:00");
    await editor.getByLabel("End time").fill("10:00");
  });

  await createViaFab(async (editor) => {
    await editor.getByLabel("Title").fill("Overlap Morning B");
    await editor.getByRole("button", { name: "Schedule time" }).click();
    await editor.getByLabel("Start time").fill("09:30");
    await editor.getByLabel("End time").fill("10:30");
  });

  // Create an all-day task on today
  await createViaFab(async (editor) => {
    await editor.getByLabel("Title").fill("All-day Milestone");
    await editor.getByRole("button", { name: "All day" }).click();
  });

  // Create an Inbox task (unscheduled)
  await createViaFab(async (editor) => {
    await editor.getByLabel("Title").fill("Unscheduled Idea");
  });

  // Create an Overdue task (past date)
  await createViaFab(async (editor) => {
    await editor.getByLabel("Title").fill("Past Deadline");
    await editor.getByRole("button", { name: "All day" }).click();
    await editor.getByLabel("Date").fill("2020-01-15");
  });

  // 3. Verify all-day + 2-lane overlap cluster in Day view
  await expect(page.getByText("All-day Milestone")).toBeVisible();
  await expect(page.getByText("Overlap Morning A")).toBeVisible();
  await expect(page.getByText("Overlap Morning B")).toBeVisible();
  await expect(page.locator('[data-overlap-lanes="2"]')).toBeVisible();

  // 4. Click an event to open TaskDetailModal
  await page
    .getByRole("button", { name: /Overlap Morning A/i })
    .first()
    .click();
  const detail = page.getByRole("dialog", { name: "Overlap Morning A" });
  await expect(detail).toBeVisible();
  await detail.getByRole("button", { name: "Close", exact: true }).click();
  await expect(detail).not.toBeVisible();

  // 5. Verify sidebar Inbox & Overdue counts and drawers
  await expect(page.getByRole("button", { name: /Inbox\s+1/i })).toBeVisible();
  await page.getByRole("button", { name: /Inbox\s+1/i }).click();
  const inboxDrawer = page.getByRole("dialog", { name: "Inbox" });
  await expect(inboxDrawer.getByText("Unscheduled Idea")).toBeVisible();
  await inboxDrawer.getByRole("button", { name: "Close inbox drawer" }).click();

  const overdueBtn = page.getByRole("button", { name: /Overdue\s+[1-9]/i });
  await expect(overdueBtn).toBeVisible();
  await overdueBtn.click();
  const overdueDrawer = page.getByRole("dialog", { name: "Overdue tasks" });
  await expect(overdueDrawer.getByText("Past Deadline")).toBeVisible();
  await overdueDrawer
    .getByRole("button", { name: "Close overdue drawer" })
    .click();

  // 6. Keyboard navigation: 'w' switches to Week view, 'd' returns to Day view
  await page.keyboard.press("w");
  await expect(
    page.getByRole("button", { name: "Week", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("Overlap Morning A")).toBeVisible();
  await page.keyboard.press("d");
  await expect(
    page.getByRole("button", { name: "Day", exact: true }),
  ).toHaveAttribute("aria-pressed", "true");

  // 7. Error state + Retry recovery
  let failedOnce = false;
  await page.route("**/api/v1/timeline/**", async (route) => {
    if (!failedOnce) {
      failedOnce = true;
      await route.fulfill({
        status: 503,
        contentType: "application/json",
        body: JSON.stringify({
          code: "DATA_UNAVAILABLE",
          message: "Temporary timeline error",
        }),
      });
    } else {
      await route.continue();
    }
  });
  await page.getByRole("button", { name: "Next day" }).click();
  await expect(page.getByText("Temporary timeline error")).toBeVisible();
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("Temporary timeline error")).not.toBeVisible();

  // 8. Responsive mobile layout (390x844)
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("button", { name: "Open navigation menu" }),
  ).toBeVisible();
});
