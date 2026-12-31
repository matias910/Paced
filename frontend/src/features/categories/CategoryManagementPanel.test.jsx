import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../../app/providers/AuthProvider.jsx";
import { clearCsrfToken } from "../../services/api/csrfStore.js";
import { createAppQueryClient } from "../../services/queries/queryClient.js";
import CategoryManagementPanel from "./CategoryManagementPanel.jsx";

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPanel() {
  const queryClient = createAppQueryClient();
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <MemoryRouter initialEntries={["/tasks"]}>
          <CategoryManagementPanel />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("CategoryManagementPanel (T01)", () => {
  beforeEach(() => {
    clearCsrfToken();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders loading, empty state, validates input, and creates/lists categories", async () => {
    const categories = [];
    const seenKeys = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const path = String(url);
      const method = (init?.method || "GET").toUpperCase();

      if (path.endsWith("/api/v1/account/") && method === "GET") {
        return jsonResponse({
          id: "00000000-0000-4000-8000-000000000010",
          email: "t01@example.com",
        });
      }
      if (path.endsWith("/api/v1/auth/csrf/") && method === "GET") {
        return jsonResponse({ csrf_token: "test-csrf-token" });
      }
      if (path.endsWith("/api/v1/categories/") && method === "GET") {
        return jsonResponse({ results: categories });
      }
      if (path.endsWith("/api/v1/categories/") && method === "POST") {
        seenKeys.push(init?.headers?.["Idempotency-Key"]);
        const body = JSON.parse(init.body);
        const created = {
          id: `00000000-0000-4000-8000-00000000001${categories.length + 1}`,
          name: body.name,
          version: "1",
        };
        categories.push(created);
        return jsonResponse(created, 201);
      }
      throw new Error(`Unexpected fetch: ${method} ${path}`);
    });

    renderPanel();

    await expect(
      screen.findByText("No categories yet"),
    ).resolves.toBeInTheDocument();

    // Reserved name rejected inline without calling API.
    const input = screen.getByLabelText("Category name");
    fireEvent.change(input, { target: { value: "Uncategorized" } });
    fireEvent.click(screen.getByRole("button", { name: "Add category" }));
    expect(
      await screen.findByText(/reserved name and cannot be used/i),
    ).toBeInTheDocument();
    expect(seenKeys).toHaveLength(0);

    // Valid name creates category with Idempotency-Key header.
    fireEvent.change(input, { target: { value: "  Deep Work  " } });
    fireEvent.click(screen.getByRole("button", { name: "Add category" }));

    await expect(screen.findByText("Deep Work")).resolves.toBeInTheDocument();
    expect(seenKeys).toHaveLength(1);
    expect(seenKeys[0]).toBeTruthy();
  });

  it("shows error state with retry and never renders list error as empty", async () => {
    let failFirst = true;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const path = String(url);
      const method = (init?.method || "GET").toUpperCase();

      if (path.endsWith("/api/v1/account/") && method === "GET") {
        return jsonResponse({
          id: "00000000-0000-4000-8000-000000000010",
          email: "t01@example.com",
        });
      }
      if (path.endsWith("/api/v1/categories/") && method === "GET") {
        if (failFirst) {
          failFirst = false;
          return jsonResponse(
            { code: "DATA_UNAVAILABLE", message: "Database unavailable." },
            503,
          );
        }
        return jsonResponse({
          results: [
            {
              id: "00000000-0000-4000-8000-000000000021",
              name: "Health",
              version: "1",
            },
          ],
        });
      }
      throw new Error(`Unexpected fetch: ${method} ${path}`);
    });

    renderPanel();

    await expect(
      screen.findByText(/database unavailable/i),
    ).resolves.toBeInTheDocument();
    expect(screen.queryByText("No categories yet")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(screen.getByText("Health")).toBeInTheDocument();
    });
  });

  it("supports inline rename with X-Expected-Version and confirmed delete with Idempotency-Key", async () => {
    let categories = [
      {
        id: "00000000-0000-4000-8000-000000000031",
        name: "Work",
        version: "1",
      },
    ];
    let patchVersionHeader = null;
    let deleteHeaders = null;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      const path = String(url);
      const method = (init?.method || "GET").toUpperCase();

      if (path.endsWith("/api/v1/account/") && method === "GET") {
        return jsonResponse({
          id: "00000000-0000-4000-8000-000000000010",
          email: "t02@example.com",
        });
      }
      if (path.endsWith("/api/v1/auth/csrf/") && method === "GET") {
        return jsonResponse({ csrf_token: "test-csrf-token" });
      }
      if (path.endsWith("/api/v1/categories/") && method === "GET") {
        return jsonResponse({ results: categories });
      }
      if (
        path.endsWith(
          "/api/v1/categories/00000000-0000-4000-8000-000000000031/",
        ) &&
        method === "PATCH"
      ) {
        patchVersionHeader = init?.headers?.["X-Expected-Version"];
        const body = JSON.parse(init.body);
        categories = [{ ...categories[0], name: body.name, version: "2" }];
        return jsonResponse(categories[0], 200);
      }
      if (
        path.endsWith(
          "/api/v1/categories/00000000-0000-4000-8000-000000000031/",
        ) &&
        method === "DELETE"
      ) {
        deleteHeaders = init?.headers;
        categories = [];
        return new Response(null, { status: 204 });
      }
      throw new Error(`Unexpected fetch: ${method} ${path}`);
    });

    renderPanel();

    await expect(screen.findByText("Work")).resolves.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Rename" }));
    fireEvent.change(screen.getByLabelText("New category name"), {
      target: { value: "Deep Work" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await expect(screen.findByText("Deep Work")).resolves.toBeInTheDocument();
    expect(patchVersionHeader).toBe("1");

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", {
      name: "Delete category?",
    });
    expect(dialog).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete category" }));

    await expect(
      screen.findByText("No categories yet"),
    ).resolves.toBeInTheDocument();
    expect(deleteHeaders["X-Expected-Version"]).toBe("2");
    expect(deleteHeaders["Idempotency-Key"]).toBeTruthy();
  });
});
