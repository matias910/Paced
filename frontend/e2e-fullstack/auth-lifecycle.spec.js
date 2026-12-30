import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const BACKEND_DIR = path.resolve(__dirname, "../../backend");
const PYTHON_BIN = path.join(BACKEND_DIR, ".venv/bin/python");

function readDecryptedRecoveryCode(email) {
  const script = `
import os, sys, django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")
django.setup()
from apps.accounts.models import RecoveryMailOutbox, User
from apps.accounts.recovery_crypto import decrypt_outbox_payload

user = User.objects.get(email=sys.argv[1])
outbox = (
    RecoveryMailOutbox.objects.filter(challenge__user=user, state="pending")
    .order_by("-created_at")
    .first()
)
assert outbox is not None, "No pending recovery outbox row found"
payload = decrypt_outbox_payload(
    challenge_id=outbox.challenge_id,
    expires_at=outbox.expires_at,
    key_id=outbox.key_id,
    encrypted_payload=bytes(outbox.encrypted_payload),
)
print(payload.code)
`;
  return execFileSync(PYTHON_BIN, ["-c", script, email], {
    cwd: BACKEND_DIR,
    env: process.env,
    encoding: "utf-8",
  }).trim();
}

test("Real full-stack Chromium acceptance: complete account lifecycle & private cache boundary", async ({
  context,
  page,
}) => {
  const uniqueSuffix = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const email = `a10-e2e-${uniqueSuffix}@example.com`;
  const pw1 = "a10-browser-initial-pass-2026!";
  const pw2 = "a10-browser-changed-pass-2026!";
  const pw3 = "a10-browser-recovered-pass-2026!";

  const apiCacheHeaders = [];
  page.on("response", (response) => {
    if (response.url().includes("/api/v1/")) {
      apiCacheHeaders.push({
        url: response.url(),
        status: response.status(),
        cacheControl: response.headers()["cache-control"],
      });
    }
  });

  // 1. Unauthenticated access to /account redirects to /auth
  await page.goto("/account");
  await expect(page).toHaveURL(/\/auth$/);
  await expect(
    page.getByRole("heading", { name: "Welcome back.", level: 1 }),
  ).toBeVisible();

  // 2. Register (2-step Sign Up) -> redirected to remembered /account or /timeline
  await page.getByRole("button", { name: "Create an account" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(pw1);
  await page.getByLabel("Confirm password", { exact: true }).fill(pw1);
  await page.getByRole("button", { name: "Create account" }).click();

  await expect(page).toHaveURL(/\/(account|timeline)$/);
  await page.goto("/account");
  await expect(page.getByText(email)).toBeVisible();

  // 3. Cross-tab private cache boundary: open sibling tab on /account, log out in tab 1
  const siblingTab = await context.newPage();
  await siblingTab.goto("/account");
  await expect(siblingTab.getByText(email)).toBeVisible();

  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/auth$/);
  // Sibling tab must react via BroadcastChannel and redirect to /auth
  await expect(siblingTab).toHaveURL(/\/auth$/, { timeout: 10_000 });
  await siblingTab.close();

  // Protected route remains blocked after logout
  await page.goto("/account");
  await expect(page).toHaveURL(/\/auth$/);

  // 4. Login: wrong password rejected, valid password succeeds
  await page.getByLabel("Email address").fill(email);
  await page
    .getByLabel("Password", { exact: true })
    .fill("wrong-password-12345!");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();

  await page.getByLabel("Password", { exact: true }).fill(pw1);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/(account|timeline)$/);

  // 5. Change password on /account -> signs out -> old password rejected, new password works
  await page.goto("/account");
  await page.getByRole("button", { name: "Change password" }).click();
  const cpDialog = page.getByRole("dialog", { name: "Change password" });
  await expect(cpDialog).toBeVisible();
  await cpDialog.getByLabel("Current password", { exact: true }).fill(pw1);
  await cpDialog.getByLabel("New password", { exact: true }).fill(pw2);
  await cpDialog.getByLabel("Confirm password", { exact: true }).fill(pw2);
  await cpDialog.getByRole("button", { name: "Save password" }).click();

  await expect(page).toHaveURL(/\/auth$/);
  await expect(page.getByText(/password has been updated/i)).toBeVisible();

  // Verify old password rejected
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(pw1);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();

  // Verify new password logs in
  await page.getByLabel("Password", { exact: true }).fill(pw2);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/(account|timeline)$/);

  // Sign out to run recovery flow
  await page.goto("/account");
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL(/\/auth$/);

  // 6. Password recovery: request -> decrypt real outbox -> verify -> reset -> login
  await page.getByRole("button", { name: "Forgot password?" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Send code" }).click();
  await expect(
    page.getByRole("heading", { name: "Check your email.", level: 1 }),
  ).toBeVisible();

  const sixDigitCode = readDecryptedRecoveryCode(email);
  expect(sixDigitCode).toMatch(/^\d{6}$/);

  await page.getByLabel("Recovery code", { exact: true }).fill(sixDigitCode);
  await page.getByRole("button", { name: "Verify code" }).click();
  await expect(
    page.getByRole("heading", { name: "Set a new password.", level: 1 }),
  ).toBeVisible();

  await page.getByLabel("New password", { exact: true }).fill(pw3);
  await page.getByLabel("Confirm password", { exact: true }).fill(pw3);
  await page.getByRole("button", { name: "Set new password" }).click();
  await expect(
    page.getByRole("heading", { name: "You're all set.", level: 1 }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Back to log in" }).click();
  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(pw3);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL(/\/(account|timeline)$/);

  // 7. Account deletion on /account -> signed out -> /account blocked -> login rejected
  await page.goto("/account");
  await expect(page.getByText(email)).toBeVisible();
  await page.getByRole("button", { name: "Delete account" }).click();

  const delDialog = page.getByRole("dialog", { name: "Delete your account?" });
  await expect(delDialog).toBeVisible();
  await delDialog.getByLabel("Confirm password", { exact: true }).fill(pw3);
  await delDialog.getByRole("checkbox").check();
  await delDialog
    .getByRole("button", { name: "Delete account", exact: true })
    .click();

  await expect(page).toHaveURL(/\/auth$/);
  await expect(
    page.getByText(/account has been permanently deleted/i),
  ).toBeVisible();

  await page.goto("/account");
  await expect(page).toHaveURL(/\/auth$/);

  await page.getByLabel("Email address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(pw3);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();

  // 8. Verify every single API response carried Cache-Control: no-store
  expect(apiCacheHeaders.length).toBeGreaterThan(10);
  for (const entry of apiCacheHeaders) {
    expect(entry.cacheControl).toBe("no-store");
  }
});
