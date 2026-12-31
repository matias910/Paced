import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../../app/providers/AuthProvider.jsx";
import { ThemeProvider } from "../../app/providers/ThemeProvider.jsx";
import { clearCsrfToken } from "../../services/api/csrfStore.js";
import { createAppQueryClient } from "../../services/queries/queryClient.js";
import TasksPage from "./TasksPage.jsx";

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderTasksPage() {
  const queryClient = createAppQueryClient();
  return render(
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <AuthProvider>
          <MemoryRouter initialEntries={["/tasks"]}>
            <TasksPage />
          </MemoryRouter>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>,
  );
}

describe("TasksPage & Shared Task Editor (T03/T04 Figma UI)", () => {
  beforeEach(() => {
    clearCsrfToken();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("creates an unscheduled task with Idempotency-Key and opens its authoritative detail view", async () => {
    const tasks = [];
    const categories = [
      {
        id: "00000000-0000-4000-8000-000000000041",
        name: "Work",
        version: "1",
      },
    ];
    let seenIdempotencyKey = null;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const path = String(url);
      const method = (init?.method || "GET").toUpperCase();

      if (path.endsWith("/api/v1/account/") && method === "GET") {
        return jsonResponse({
          id: "00000000-0000-4000-8000-000000000010",
          email: "t03@example.com",
        });
      }
      if (path.endsWith("/api/v1/auth/csrf/") && method === "GET") {
        return jsonResponse({ csrf_token: "test-csrf" });
      }
      if (path.endsWith("/api/v1/categories/") && method === "GET") {
        return jsonResponse({ results: categories });
      }
      if (path.includes("/api/v1/overview/") && method === "GET") {
        return jsonResponse({
          as_of: "2026-12-31T00:00:00.000Z",
          display_timezone: "UTC",
          pending: tasks.filter((t) => t.status === "pending").length,
          overdue: 0,
          completed: tasks.filter((t) => t.status === "completed").length,
        });
      }
      if (path.includes("/api/v1/inbox/") && method === "GET") {
        return jsonResponse({
          as_of: "2026-12-31T00:00:00.000Z",
          display_timezone: "UTC",
          results: tasks.filter((t) => t.schedule?.kind === "unscheduled"),
        });
      }
      if (path.includes("/api/v1/activities/") && method === "GET") {
        return jsonResponse({
          as_of: "2026-12-31T00:00:00.000Z",
          display_timezone: "UTC",
          snapshot: "snap1",
          next_cursor: null,
          results: tasks,
        });
      }
      if (path.includes("/api/v1/tasks/?") && method === "POST") {
        seenIdempotencyKey = init?.headers?.["Idempotency-Key"];
        const body = JSON.parse(init.body);
        const created = {
          id: "00000000-0000-4000-8000-000000000099",
          title: body.title,
          description: body.description ?? null,
          category: categories.find((c) => c.id === body.category_id) ?? null,
          priority: body.priority ?? null,
          effort: body.effort ?? null,
          status: "pending",
          completed_at: null,
          is_overdue: false,
          reminder: { mode: "off", effective_timing: null },
          version: "1",
          type: "task",
          schedule: { kind: "unscheduled" },
        };
        tasks.unshift(created);
        return jsonResponse(created, 201);
      }
      if (
        path.includes("/api/v1/tasks/00000000-0000-4000-8000-000000000099/") &&
        method === "GET"
      ) {
        return jsonResponse(tasks[0], 200);
      }
      throw new Error(`Unexpected fetch: ${method} ${path}`);
    });

    renderTasksPage();

    await expect(
      screen.findByText("No tasks found"),
    ).resolves.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Create task" }));
    const editor = await screen.findByRole("dialog", { name: "Create task" });
    expect(editor).toBeInTheDocument();

    fireEvent.change(within(editor).getByLabelText("Title"), {
      target: { value: "Review architecture" },
    });
    fireEvent.change(within(editor).getByLabelText("Description"), {
      target: { value: "Check T03 constraints" },
    });
    fireEvent.change(within(editor).getByLabelText("Category"), {
      target: { value: categories[0].id },
    });
    fireEvent.click(
      within(editor).getByRole("button", { name: "More properties" }),
    );
    fireEvent.click(
      within(editor).getByRole("button", { name: "Priority: High" }),
    );
    fireEvent.click(
      within(editor).getByRole("button", { name: "Create task" }),
    );

    const taskButton = await screen.findByRole("button", {
      name: /Review architecture/i,
    });
    expect(seenIdempotencyKey).toBeTruthy();

    // Open task detail panel -> triggers GET /api/v1/tasks/{id}/
    fireEvent.click(taskButton);
    const detailDialog = await screen.findByRole("dialog", {
      name: "Review architecture",
    });
    expect(detailDialog).toBeInTheDocument();
    expect(
      await screen.findByText("Check T03 constraints"),
    ).toBeInTheDocument();
    expect(
      within(detailDialog).getByText("Unscheduled (Inbox)"),
    ).toBeInTheDocument();
  });
});
