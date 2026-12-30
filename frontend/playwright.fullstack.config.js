import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e-fullstack",
  workers: 1,
  timeout: 60_000,
  reporter: "list",
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  use: {
    baseURL: process.env.PACED_FULLSTACK_BASE_URL || "http://127.0.0.1:5173",
    trace: "retain-on-failure",
  },
});
