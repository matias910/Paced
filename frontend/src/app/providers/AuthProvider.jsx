import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  bootstrapCsrf,
  changePasswordAccount,
  deleteAccount as deleteAccountApi,
  getCurrentAccount,
  loginAccount,
  logoutAccount,
  registerAccount,
} from "../../services/api/authApi.js";
import { clearCsrfToken } from "../../services/api/csrfStore.js";
import {
  isAbortError,
  isAuthenticationRequiredError,
  isCsrfFailedError,
  isNetworkOrUnavailableError,
} from "../../services/api/errors.js";
import { accountQueryKey } from "../../services/queries/queryClient.js";

const AUTH_BROADCAST_CHANNEL = "paced-auth-lifecycle";

export const AUTH_STATUS = Object.freeze({
  INITIALIZING: "initializing",
  AUTHENTICATED: "authenticated",
  SIGNED_OUT: "signed_out",
  UNAVAILABLE: "unavailable",
});

const AuthContext = createContext(null);

function broadcastAuthInvalidation(channel) {
  if (!channel) {
    return;
  }
  try {
    // Non-secret signal only: never broadcast tokens, emails, or user IDs.
    channel.postMessage({ type: "auth_changed" });
  } catch {
    // Ignore closed channel errors in non-browser test environments.
  }
}

export function AuthProvider({ children }) {
  const queryClient = useQueryClient();

  const [status, setStatus] = useState(AUTH_STATUS.INITIALIZING);
  const [account, setAccount] = useState(null);
  const [authGeneration, setAuthGeneration] = useState(0);
  const [unavailableError, setUnavailableError] = useState(null);
  const [logoutNotice, setLogoutNotice] = useState(null);

  const generationRef = useRef(0);
  const ownerIdRef = useRef(null);
  const verifyAbortRef = useRef(null);
  const isMutatingRef = useRef(false);
  const channelRef = useRef(null);

  const abortPendingVerify = useCallback(() => {
    if (verifyAbortRef.current) {
      verifyAbortRef.current.abort();
      verifyAbortRef.current = null;
    }
  }, []);

  const clearPrivateState = useCallback(
    ({ clearToken = true } = {}) => {
      abortPendingVerify();
      generationRef.current += 1;
      ownerIdRef.current = null;
      const nextGen = generationRef.current;
      setAuthGeneration(nextGen);
      queryClient.cancelQueries();
      queryClient.clear();
      if (clearToken) {
        clearCsrfToken();
      }
      return nextGen;
    },
    [abortPendingVerify, queryClient],
  );

  const executeSessionCheck = useCallback(async () => {
    if (isMutatingRef.current) {
      return;
    }

    abortPendingVerify();
    const controller = new AbortController();
    verifyAbortRef.current = controller;
    const capturedGeneration = generationRef.current;

    try {
      const verifiedAccount = await getCurrentAccount({
        signal: controller.signal,
      });

      // Stale-response guard: reject late completion from an older generation.
      if (capturedGeneration !== generationRef.current) {
        return;
      }
      // If another owner became active concurrently, reject stale payload.
      if (
        ownerIdRef.current !== null &&
        ownerIdRef.current !== verifiedAccount.id
      ) {
        return;
      }

      ownerIdRef.current = verifiedAccount.id;
      queryClient.setQueryData(
        accountQueryKey(verifiedAccount.id, capturedGeneration),
        verifiedAccount,
      );
      setAccount(verifiedAccount);
      setStatus(AUTH_STATUS.AUTHENTICATED);
      setUnavailableError(null);
      setLogoutNotice(null);
    } catch (error) {
      if (isAbortError(error) || capturedGeneration !== generationRef.current) {
        return;
      }

      if (isAuthenticationRequiredError(error)) {
        clearPrivateState({ clearToken: true });
        setAccount(null);
        setStatus(AUTH_STATUS.SIGNED_OUT);
        setUnavailableError(null);
        return;
      }

      if (isNetworkOrUnavailableError(error)) {
        // Network or 5xx outage is UNAVAILABLE — never assumed signed out.
        setStatus(AUTH_STATUS.UNAVAILABLE);
        setUnavailableError(error);
        return;
      }

      setStatus(AUTH_STATUS.UNAVAILABLE);
      setUnavailableError(error);
    }
  }, [abortPendingVerify, clearPrivateState, queryClient]);

  const verifySession = useCallback(
    async ({ silent = false } = {}) => {
      if (isMutatingRef.current) {
        return;
      }
      if (!silent) {
        setStatus(AUTH_STATUS.INITIALIZING);
        setUnavailableError(null);
      }
      await executeSessionCheck();
    },
    [executeSessionCheck],
  );

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (!cancelled) {
        void executeSessionCheck();
      }
    });
    return () => {
      cancelled = true;
      abortPendingVerify();
    };
  }, [executeSessionCheck, abortPendingVerify]);

  // Cross-tab non-secret invalidation + window focus revalidation.
  useEffect(() => {
    let channel = null;
    if (typeof window !== "undefined" && "BroadcastChannel" in window) {
      channel = new BroadcastChannel(AUTH_BROADCAST_CHANNEL);
      channelRef.current = channel;
      channel.onmessage = (event) => {
        if (event?.data?.type === "auth_changed") {
          clearPrivateState({ clearToken: true });
          setAccount(null);
          verifySession({ silent: false });
        }
      };
    }

    const handleFocus = () => {
      if (!isMutatingRef.current && ownerIdRef.current !== null) {
        verifySession({ silent: true });
      }
    };

    window.addEventListener("focus", handleFocus);
    return () => {
      window.removeEventListener("focus", handleFocus);
      if (channel) {
        channel.close();
        channelRef.current = null;
      }
    };
  }, [clearPrivateState, verifySession]);

  const register = useCallback(
    async ({ email, password, passwordConfirmation }) => {
      if (isMutatingRef.current) {
        return null;
      }
      isMutatingRef.current = true;
      abortPendingVerify();

      try {
        const result = await registerAccount({
          email,
          password,
          passwordConfirmation,
        });

        // Clear any prior owner's private state, advance generation, bind new owner.
        const nextGen = clearPrivateState({ clearToken: false });
        ownerIdRef.current = result.account.id;
        queryClient.setQueryData(
          accountQueryKey(result.account.id, nextGen),
          result.account,
        );
        setAccount(result.account);
        setStatus(AUTH_STATUS.AUTHENTICATED);
        setUnavailableError(null);
        setLogoutNotice(null);
        broadcastAuthInvalidation(channelRef.current);
        return result.account;
      } catch (error) {
        if (isCsrfFailedError(error)) {
          // Refresh masked token for the user's next explicit retry (no auto-replay).
          bootstrapCsrf().catch(() => {});
        }
        throw error;
      } finally {
        isMutatingRef.current = false;
      }
    },
    [abortPendingVerify, clearPrivateState, queryClient],
  );

  const login = useCallback(
    async ({ email, password }) => {
      if (isMutatingRef.current) {
        return null;
      }
      isMutatingRef.current = true;
      abortPendingVerify();

      try {
        const result = await loginAccount({ email, password });

        const nextGen = clearPrivateState({ clearToken: false });
        ownerIdRef.current = result.account.id;
        queryClient.setQueryData(
          accountQueryKey(result.account.id, nextGen),
          result.account,
        );
        setAccount(result.account);
        setStatus(AUTH_STATUS.AUTHENTICATED);
        setUnavailableError(null);
        setLogoutNotice(null);
        broadcastAuthInvalidation(channelRef.current);
        return result.account;
      } catch (error) {
        if (isCsrfFailedError(error)) {
          bootstrapCsrf().catch(() => {});
        }
        throw error;
      } finally {
        isMutatingRef.current = false;
      }
    },
    [abortPendingVerify, clearPrivateState, queryClient],
  );

  const logout = useCallback(async () => {
    if (isMutatingRef.current) {
      return;
    }
    isMutatingRef.current = true;
    abortPendingVerify();

    try {
      await logoutAccount();
      clearPrivateState({ clearToken: true });
      setAccount(null);
      setStatus(AUTH_STATUS.SIGNED_OUT);
      setUnavailableError(null);
      setLogoutNotice(null);
      broadcastAuthInvalidation(channelRef.current);
    } catch (error) {
      if (isAuthenticationRequiredError(error)) {
        clearPrivateState({ clearToken: true });
        setAccount(null);
        setStatus(AUTH_STATUS.SIGNED_OUT);
        setUnavailableError(null);
        setLogoutNotice(null);
        broadcastAuthInvalidation(channelRef.current);
        return;
      }

      if (isCsrfFailedError(error)) {
        // Refresh CSRF for an explicit retry; do not silently replay logout.
        bootstrapCsrf().catch(() => {});
        throw error;
      }

      // Unknown / network logout outcome: clear local private view honestly
      // while warning that the server session may still exist until expiry/retry.
      clearPrivateState({ clearToken: true });
      setAccount(null);
      setStatus(AUTH_STATUS.SIGNED_OUT);
      setUnavailableError(null);
      setLogoutNotice(
        "Could not confirm sign-out with the server. Local data was cleared, " +
          "but your server session may still be active until it expires.",
      );
      broadcastAuthInvalidation(channelRef.current);
    } finally {
      isMutatingRef.current = false;
    }
  }, [abortPendingVerify, clearPrivateState]);

  const handleSessionExpired = useCallback(() => {
    clearPrivateState({ clearToken: true });
    setAccount(null);
    setStatus(AUTH_STATUS.SIGNED_OUT);
    setUnavailableError(null);
    broadcastAuthInvalidation(channelRef.current);
  }, [clearPrivateState]);

  const changePassword = useCallback(
    async ({ currentPassword, newPassword, passwordConfirmation }) => {
      if (isMutatingRef.current) {
        return { outcome: "busy" };
      }
      isMutatingRef.current = true;
      abortPendingVerify();

      try {
        await changePasswordAccount({
          currentPassword,
          newPassword,
          passwordConfirmation,
        });
        clearPrivateState({ clearToken: true });
        setAccount(null);
        setStatus(AUTH_STATUS.SIGNED_OUT);
        setUnavailableError(null);
        setLogoutNotice(
          "Your password has been updated. Log in with your new password to continue.",
        );
        broadcastAuthInvalidation(channelRef.current);
        return { outcome: "changed" };
      } catch (error) {
        if (isAuthenticationRequiredError(error)) {
          clearPrivateState({ clearToken: true });
          setAccount(null);
          setStatus(AUTH_STATUS.SIGNED_OUT);
          setUnavailableError(null);
          setLogoutNotice("Your session has expired. Please log in again.");
          broadcastAuthInvalidation(channelRef.current);
          return { outcome: "session_expired" };
        }

        if (isCsrfFailedError(error)) {
          // Refresh token for explicit user retry; never auto-replay.
          bootstrapCsrf().catch(() => {});
          throw error;
        }

        if (isNetworkOrUnavailableError(error)) {
          // Unknown sensitive-operation outcome: clear private state & do not retry.
          clearPrivateState({ clearToken: true });
          setAccount(null);
          setStatus(AUTH_STATUS.SIGNED_OUT);
          setUnavailableError(null);
          setLogoutNotice(
            "Could not confirm whether your password change completed. Local session data was cleared — please log in to check your account.",
          );
          broadcastAuthInvalidation(channelRef.current);
          return { outcome: "unknown" };
        }

        // Known rejection (e.g., 400 validation or 429 rate limit): keep session & show error.
        throw error;
      } finally {
        isMutatingRef.current = false;
      }
    },
    [abortPendingVerify, clearPrivateState],
  );

  const deleteAccount = useCallback(
    async ({ currentPassword, confirmIrreversible }) => {
      if (isMutatingRef.current) {
        return { outcome: "busy" };
      }
      isMutatingRef.current = true;
      abortPendingVerify();

      try {
        await deleteAccountApi({
          currentPassword,
          confirmIrreversible,
        });
        clearPrivateState({ clearToken: true });
        setAccount(null);
        setStatus(AUTH_STATUS.SIGNED_OUT);
        setUnavailableError(null);
        setLogoutNotice("Your account has been permanently deleted.");
        broadcastAuthInvalidation(channelRef.current);
        return { outcome: "deleted" };
      } catch (error) {
        if (isAuthenticationRequiredError(error)) {
          clearPrivateState({ clearToken: true });
          setAccount(null);
          setStatus(AUTH_STATUS.SIGNED_OUT);
          setUnavailableError(null);
          setLogoutNotice("Your session has expired. Please log in again.");
          broadcastAuthInvalidation(channelRef.current);
          return { outcome: "session_expired" };
        }

        if (isCsrfFailedError(error)) {
          bootstrapCsrf().catch(() => {});
          throw error;
        }

        if (isNetworkOrUnavailableError(error)) {
          // Unknown outcome: clear private state, do NOT claim deletion or auto-retry.
          clearPrivateState({ clearToken: true });
          setAccount(null);
          setStatus(AUTH_STATUS.SIGNED_OUT);
          setUnavailableError(null);
          setLogoutNotice(
            "Could not confirm whether your account was deleted. Local session data was cleared — check your account status before retrying.",
          );
          broadcastAuthInvalidation(channelRef.current);
          return { outcome: "unknown" };
        }

        throw error;
      } finally {
        isMutatingRef.current = false;
      }
    },
    [abortPendingVerify, clearPrivateState],
  );

  const value = useMemo(
    () => ({
      status,
      account,
      authGeneration,
      unavailableError,
      logoutNotice,
      verifySession,
      register,
      login,
      logout,
      changePassword,
      deleteAccount,
      handleSessionExpired,
    }),
    [
      status,
      account,
      authGeneration,
      unavailableError,
      logoutNotice,
      verifySession,
      register,
      login,
      logout,
      changePassword,
      deleteAccount,
      handleSessionExpired,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider.");
  }
  return context;
}
