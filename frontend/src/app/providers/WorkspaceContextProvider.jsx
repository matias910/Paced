import { createContext, useCallback, useContext, useMemo, useRef } from "react";
import { AUTH_STATUS, useAuth } from "./AuthProvider.jsx";

const WorkspaceContext = createContext(null);

const ALLOWED_ORIGIN_PATHS = new Set(["/timeline", "/tasks"]);

export function isValidSnapshotForSession(snapshot, ownerId, authGeneration) {
  if (!snapshot || typeof snapshot !== "object") return false;
  if (!ownerId || typeof authGeneration !== "number") return false;
  return (
    snapshot.ownerId === ownerId && snapshot.authGeneration === authGeneration
  );
}

export function sanitizeOriginRoute(origin) {
  if (
    !origin ||
    typeof origin !== "object" ||
    typeof origin.pathname !== "string" ||
    !ALLOWED_ORIGIN_PATHS.has(origin.pathname)
  ) {
    return { pathname: "/timeline", search: "", label: "Timeline" };
  }
  const search =
    typeof origin.search === "string" &&
    (origin.search === "" || origin.search.startsWith("?"))
      ? origin.search
      : "";
  const label = origin.pathname === "/tasks" ? "Tasks" : "Timeline";
  return { pathname: origin.pathname, search, label };
}

/**
 * In-memory workspace context restoration provider (Phase 06.5 M06 / H06).
 *
 * Security & privacy invariants:
 * - Strictly in-memory (NEVER written to localStorage/sessionStorage/IndexedDB).
 * - Every snapshot is tagged with `(ownerId, authGeneration)`.
 * - Any logout, session expiry, account switch, or generation bump immediately
 *   invalidates all previous snapshots so zero private context can leak.
 */
export function WorkspaceContextProvider({ children }) {
  const { status, account, authGeneration } = useAuth();
  const isAuthenticated =
    status === AUTH_STATUS.AUTHENTICATED && Boolean(account?.id);
  const ownerId = isAuthenticated ? account.id : null;

  const storeRef = useRef({
    ownerId: null,
    authGeneration: -1,
    origin: null,
    timeline: null,
    tasks: null,
    drafts: {},
  });

  const ensureCurrentStore = useCallback(() => {
    if (!isAuthenticated || !ownerId) {
      storeRef.current = {
        ownerId: null,
        authGeneration: -1,
        origin: null,
        timeline: null,
        tasks: null,
        drafts: {},
      };
      return null;
    }
    const current = storeRef.current;
    if (
      current.ownerId !== ownerId ||
      current.authGeneration !== authGeneration
    ) {
      storeRef.current = {
        ownerId,
        authGeneration,
        origin: null,
        timeline: null,
        tasks: null,
        drafts: {},
      };
    }
    return storeRef.current;
  }, [isAuthenticated, ownerId, authGeneration]);

  const saveOriginRoute = useCallback(
    (origin) => {
      const store = ensureCurrentStore();
      if (!store) return;
      store.origin = {
        ...sanitizeOriginRoute(origin),
        ownerId: store.ownerId,
        authGeneration: store.authGeneration,
      };
    },
    [ensureCurrentStore],
  );

  const getOriginRoute = useCallback(() => {
    const store = ensureCurrentStore();
    if (
      !store ||
      !isValidSnapshotForSession(store.origin, ownerId, authGeneration)
    ) {
      return { pathname: "/timeline", search: "", label: "Timeline" };
    }
    return sanitizeOriginRoute(store.origin);
  }, [ensureCurrentStore, ownerId, authGeneration]);

  const saveTimelineSnapshot = useCallback(
    (snapshot) => {
      const store = ensureCurrentStore();
      if (!store || !snapshot || typeof snapshot !== "object") return;
      store.timeline = {
        ...snapshot,
        ownerId: store.ownerId,
        authGeneration: store.authGeneration,
      };
    },
    [ensureCurrentStore],
  );

  const getTimelineSnapshot = useCallback(() => {
    const store = ensureCurrentStore();
    if (
      !store ||
      !isValidSnapshotForSession(store.timeline, ownerId, authGeneration)
    ) {
      return null;
    }
    return store.timeline;
  }, [ensureCurrentStore, ownerId, authGeneration]);

  const saveTasksSnapshot = useCallback(
    (snapshot) => {
      const store = ensureCurrentStore();
      if (!store || !snapshot || typeof snapshot !== "object") return;
      store.tasks = {
        ...snapshot,
        ownerId: store.ownerId,
        authGeneration: store.authGeneration,
      };
    },
    [ensureCurrentStore],
  );

  const getTasksSnapshot = useCallback(() => {
    const store = ensureCurrentStore();
    if (
      !store ||
      !isValidSnapshotForSession(store.tasks, ownerId, authGeneration)
    ) {
      return null;
    }
    return store.tasks;
  }, [ensureCurrentStore, ownerId, authGeneration]);

  const saveEditorDraft = useCallback(
    (scope, draftPayload) => {
      const store = ensureCurrentStore();
      if (!store || !scope) return;
      if (!draftPayload) {
        delete store.drafts[scope];
        return;
      }
      store.drafts[scope] = {
        ...draftPayload,
        ownerId: store.ownerId,
        authGeneration: store.authGeneration,
      };
    },
    [ensureCurrentStore],
  );

  const getEditorDraft = useCallback(
    (scope) => {
      const store = ensureCurrentStore();
      if (!store || !scope) return null;
      const entry = store.drafts[scope];
      if (!isValidSnapshotForSession(entry, ownerId, authGeneration)) {
        return null;
      }
      return entry;
    },
    [ensureCurrentStore, ownerId, authGeneration],
  );

  const clearEditorDraft = useCallback(
    (scope) => {
      const store = ensureCurrentStore();
      if (!store || !scope) return;
      delete store.drafts[scope];
    },
    [ensureCurrentStore],
  );

  const value = useMemo(
    () => ({
      saveOriginRoute,
      getOriginRoute,
      saveTimelineSnapshot,
      getTimelineSnapshot,
      saveTasksSnapshot,
      getTasksSnapshot,
      saveEditorDraft,
      getEditorDraft,
      clearEditorDraft,
    }),
    [
      saveOriginRoute,
      getOriginRoute,
      saveTimelineSnapshot,
      getTimelineSnapshot,
      saveTasksSnapshot,
      getTasksSnapshot,
      saveEditorDraft,
      getEditorDraft,
      clearEditorDraft,
    ],
  );

  return (
    <WorkspaceContext.Provider value={value}>
      {children}
    </WorkspaceContext.Provider>
  );
}

const FALLBACK_WORKSPACE_CONTEXT = Object.freeze({
  saveOriginRoute: () => {},
  getOriginRoute: () => ({
    pathname: "/timeline",
    search: "",
    label: "Timeline",
  }),
  saveTimelineSnapshot: () => {},
  getTimelineSnapshot: () => null,
  saveTasksSnapshot: () => {},
  getTasksSnapshot: () => null,
  saveEditorDraft: () => {},
  getEditorDraft: () => null,
  clearEditorDraft: () => {},
});

export function useWorkspaceContext() {
  return useContext(WorkspaceContext) || FALLBACK_WORKSPACE_CONTEXT;
}
