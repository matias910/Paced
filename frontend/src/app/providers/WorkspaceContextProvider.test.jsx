import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AUTH_STATUS } from "./AuthProvider.jsx";
import {
  WorkspaceContextProvider,
  isValidSnapshotForSession,
  sanitizeOriginRoute,
  useWorkspaceContext,
} from "./WorkspaceContextProvider.jsx";

let mockAuthState = {
  status: AUTH_STATUS.AUTHENTICATED,
  account: { id: "owner-A", email: "a@example.com" },
  authGeneration: 1,
};

vi.mock("./AuthProvider.jsx", () => ({
  AUTH_STATUS: {
    INITIALIZING: "initializing",
    AUTHENTICATED: "authenticated",
    SIGNED_OUT: "signed_out",
    UNAVAILABLE: "unavailable",
  },
  useAuth: () => mockAuthState,
}));

function ContextHarness({ onReady }) {
  const ctx = useWorkspaceContext();
  onReady(ctx);
  const origin = ctx.getOriginRoute();
  return (
    <div>
      <span data-testid="origin">{`${origin.pathname}${origin.search}`}</span>
    </div>
  );
}

describe("WorkspaceContextProvider (Phase 06.5 M06)", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    mockAuthState = {
      status: AUTH_STATUS.AUTHENTICATED,
      account: { id: "owner-A", email: "a@example.com" },
      authGeneration: 1,
    };
  });

  it("validates owner and generation strictly and sanitizes origin routes", () => {
    const snap = { ownerId: "owner-A", authGeneration: 2, viewMode: "week" };
    expect(isValidSnapshotForSession(snap, "owner-A", 2)).toBe(true);
    expect(isValidSnapshotForSession(snap, "owner-B", 2)).toBe(false);
    expect(isValidSnapshotForSession(snap, "owner-A", 3)).toBe(false);
    expect(isValidSnapshotForSession(null, "owner-A", 2)).toBe(false);

    expect(
      sanitizeOriginRoute({ pathname: "/tasks", search: "?priority=high" }),
    ).toEqual({ pathname: "/tasks", search: "?priority=high", label: "Tasks" });
    expect(
      sanitizeOriginRoute({ pathname: "https://evil.example", search: "?x=1" }),
    ).toEqual({ pathname: "/timeline", search: "", label: "Timeline" });
    expect(sanitizeOriginRoute({ pathname: "/auth", search: "" })).toEqual({
      pathname: "/timeline",
      search: "",
      label: "Timeline",
    });
  });

  it("restores origin, filters, timeline snapshot, and drafts for same owner/generation, and isolates on logout/switch", () => {
    let latestCtx = null;
    const { rerender } = render(
      <WorkspaceContextProvider>
        <ContextHarness onReady={(ctx) => (latestCtx = ctx)} />
      </WorkspaceContextProvider>,
    );

    act(() => {
      latestCtx.saveOriginRoute({
        pathname: "/tasks",
        search: "?priority=high&status=pending",
      });
      latestCtx.saveTimelineSnapshot({
        viewMode: "week",
        selectedDate: "2027-01-04",
        activeDrawer: "inbox",
      });
      latestCtx.saveEditorDraft("timeline", {
        mode: "create",
        draft: { title: "Unsaved Private Draft" },
      });
    });

    expect(latestCtx.getOriginRoute()).toEqual({
      pathname: "/tasks",
      search: "?priority=high&status=pending",
      label: "Tasks",
    });
    expect(latestCtx.getTimelineSnapshot()).toMatchObject({
      viewMode: "week",
      selectedDate: "2027-01-04",
      activeDrawer: "inbox",
    });
    expect(latestCtx.getEditorDraft("timeline")?.draft?.title).toBe(
      "Unsaved Private Draft",
    );

    // Strictly in-memory: never persists private workspace context to web storage
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);

    // Generation bump (e.g. re-login or logout) immediately invalidates snapshots
    mockAuthState = {
      status: AUTH_STATUS.AUTHENTICATED,
      account: { id: "owner-A", email: "a@example.com" },
      authGeneration: 2,
    };
    rerender(
      <WorkspaceContextProvider>
        <ContextHarness onReady={(ctx) => (latestCtx = ctx)} />
      </WorkspaceContextProvider>,
    );
    expect(latestCtx.getTimelineSnapshot()).toBeNull();
    expect(latestCtx.getEditorDraft("timeline")).toBeNull();
    expect(screen.getByTestId("origin")).toHaveTextContent("/timeline");

    // Different owner cannot see any prior snapshot
    act(() => {
      latestCtx.saveEditorDraft("tasks", {
        mode: "create",
        draft: { title: "Owner A Secret" },
      });
    });
    mockAuthState = {
      status: AUTH_STATUS.AUTHENTICATED,
      account: { id: "owner-B", email: "b@example.com" },
      authGeneration: 3,
    };
    rerender(
      <WorkspaceContextProvider>
        <ContextHarness onReady={(ctx) => (latestCtx = ctx)} />
      </WorkspaceContextProvider>,
    );
    expect(latestCtx.getEditorDraft("tasks")).toBeNull();
  });
});
