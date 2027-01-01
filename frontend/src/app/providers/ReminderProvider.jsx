import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AUTH_STATUS, useAuth } from "./AuthProvider.jsx";
import ReminderToastStack from "../../components/ui/ReminderToastStack.jsx";
import { ReminderCoordinator } from "../../services/reminders/reminderCoordinator.js";
import {
  getDesktopNotificationPermission,
  requestDesktopNotificationPermission,
} from "../../utils/notificationPermission.js";

const ReminderContext = createContext(null);

export function ReminderProvider({ children }) {
  const { status, account, authGeneration, handleSessionExpired } = useAuth();
  const [activeReminders, setActiveReminders] = useState([]);
  const [permissionState, setPermissionState] = useState(() =>
    getDesktopNotificationPermission(),
  );
  const [isRequestingPermission, setIsRequestingPermission] = useState(false);

  const coordinatorRef = useRef(null);

  const refreshPermissionState = useCallback(() => {
    setPermissionState(getDesktopNotificationPermission());
  }, []);

  // Keep permission state fresh when returning from browser settings
  useEffect(() => {
    if (typeof window === "undefined") return undefined;
    window.addEventListener("focus", refreshPermissionState);
    document.addEventListener("visibilitychange", refreshPermissionState);
    return () => {
      window.removeEventListener("focus", refreshPermissionState);
      document.removeEventListener("visibilitychange", refreshPermissionState);
    };
  }, [refreshPermissionState]);

  const requestDesktopPermission = useCallback(async () => {
    setIsRequestingPermission(true);
    try {
      const next = await requestDesktopNotificationPermission();
      setPermissionState(next);
      return next;
    } finally {
      setIsRequestingPermission(false);
    }
  }, []);

  const dismissReminder = useCallback((claimId) => {
    setActiveReminders((prev) =>
      prev.filter((item) => item.claimId !== claimId),
    );
  }, []);

  const syncNow = useCallback(() => {
    if (coordinatorRef.current) {
      void coordinatorRef.current.syncNow();
    }
  }, []);

  // Bind coordinator lifecycle strictly to authenticated owner + authGeneration.
  // Any logout, account switch, or generation bump stops old coordinator and
  // clears all in-app reminder banners immediately.
  useEffect(() => {
    if (status !== AUTH_STATUS.AUTHENTICATED || !account?.id) {
      if (coordinatorRef.current) {
        coordinatorRef.current.stop();
        coordinatorRef.current = null;
      }
      return undefined;
    }

    const activeOwnerId = account.id;
    const activeGen = authGeneration;

    const coordinator = new ReminderCoordinator({
      ownerId: activeOwnerId,
      authGeneration: activeGen,
      onInAppReminder: (reminder) => {
        setActiveReminders((prev) => {
          if (prev.some((r) => r.claimId === reminder.claimId)) {
            return prev;
          }
          return [
            ...prev,
            { ...reminder, ownerId: activeOwnerId, authGeneration: activeGen },
          ];
        });
      },
      onSessionExpired: () => {
        setActiveReminders([]);
        handleSessionExpired();
      },
    });

    coordinatorRef.current = coordinator;
    coordinator.start();

    return () => {
      coordinator.stop();
      if (coordinatorRef.current === coordinator) {
        coordinatorRef.current = null;
      }
      setActiveReminders([]);
    };
  }, [status, account?.id, authGeneration, handleSessionExpired]);

  const accountId = account?.id || null;

  const visibleReminders = useMemo(() => {
    if (status !== AUTH_STATUS.AUTHENTICATED || !accountId) {
      return [];
    }
    return activeReminders.filter(
      (r) => r.ownerId === accountId && r.authGeneration === authGeneration,
    );
  }, [activeReminders, status, accountId, authGeneration]);

  const value = useMemo(
    () => ({
      activeReminders: visibleReminders,
      dismissReminder,
      permissionState,
      isRequestingPermission,
      requestDesktopPermission,
      refreshPermissionState,
      syncNow,
    }),
    [
      visibleReminders,
      dismissReminder,
      permissionState,
      isRequestingPermission,
      requestDesktopPermission,
      refreshPermissionState,
      syncNow,
    ],
  );

  return (
    <ReminderContext.Provider value={value}>
      {children}
      <ReminderToastStack
        reminders={visibleReminders}
        onDismiss={dismissReminder}
      />
    </ReminderContext.Provider>
  );
}

export function useReminders() {
  const context = useContext(ReminderContext);
  if (!context) {
    throw new Error("useReminders must be used within a ReminderProvider.");
  }
  return context;
}
