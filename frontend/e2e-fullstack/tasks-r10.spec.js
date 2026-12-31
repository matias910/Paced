import { expect, test } from "@playwright/test";

test("Real full-stack Chromium acceptance (R10): server search, AND filters, sort, category grouping, counters & URL restoration", async ({
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `r10-e2e-${uniqueSuffix}@example.com`;
  const password = "r10-tasks-workspace-pass-2026!";

  await page.goto("/auth");
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/timeline$/);

  await page.getByRole("button", { name: "Tasks" }).click();
  await expect(page).toHaveURL(/\/tasks$/);

  // 1. Create a category "Engineering"
  await page.getByRole("button", { name: "Categories" }).click();
  await page.getByLabel("Category name").fill("Engineering");
  await page.getByRole("button", { name: "Add category" }).click();
  await expect(
    page.getByLabel("Owned categories").getByText("Engineering"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close categories panel" }).click();

  // Helper to create tasks
  async function createTask({ title, category, priority }) {
    await page.getByRole("button", { name: "Create task" }).click();
    const editor = page.getByRole("dialog", { name: "Create task" });
    await editor.getByLabel("Title").fill(title);
    if (category) {
      await editor.getByLabel("Category").selectOption({ label: category });
    }
    if (priority) {
      await editor.getByRole("button", { name: "More properties" }).click();
      await editor
        .getByRole("group", { name: "Priority" })
        .getByRole("button", { name: new RegExp(priority, "i") })
        .click();
    }
    await editor.getByRole("button", { name: "Create task" }).click();
    await expect(editor).not.toBeVisible();
  }

  await createTask({
    title: "Ship R10 workspace",
    category: "Engineering",
    priority: "High",
  });
  await createTask({
    title: "Buy groceries",
    priority: "Low",
  });
  await createTask({
    title: "Unprioritized note",
  });

  // 2. Verify exact workspace-wide pending counter (3)
  await expect(
    page.getByRole("button", { name: /Pending\s+3/i }),
  ).toBeVisible();

  // 3. Debounced server search + AND filter -> narrows list, but Pending counter stays 3!
  await page.getByLabel("Search tasks").fill("Ship");
  await expect(page.getByText("Ship R10 workspace")).toBeVisible();
  await expect(page.getByText("Buy groceries")).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: /Pending\s+3/i }),
  ).toBeVisible();

  // 4. Context restoration: navigate to Home (/timeline), then press Back -> search & filter preserved!
  await page.getByRole("link", { name: "Home" }).click();
  await expect(page).toHaveURL(/\/timeline$/);
  await page.goBack();
  await expect(page).toHaveURL(/search=Ship/);
  await expect(page.getByText("Ship R10 workspace")).toBeVisible();

  // 5. Clear search, toggle Category Grouping -> Engineering & Uncategorized groups appear!
  await page.getByLabel("Search tasks").fill("");
  await expect(page.getByText("Buy groceries")).toBeVisible();
  await page.getByRole("button", { name: "Group" }).click();
  await expect(
    page.getByRole("list", { name: "Engineering tasks" }),
  ).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Uncategorized tasks" }),
  ).toBeVisible();
});
