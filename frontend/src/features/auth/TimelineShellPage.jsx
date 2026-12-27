import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import { isCsrfFailedError } from "../../services/api/errors.js";

export default function TimelineShellPage() {
  const { account, logout } = useAuth();
  const navigate = useNavigate();
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState(null);

  const handleLogout = async () => {
    if (isLoggingOut) {
      return;
    }
    setIsLoggingOut(true);
    setLogoutError(null);
    try {
      await logout();
      navigate("/auth", { replace: true });
    } catch (error) {
      if (isCsrfFailedError(error)) {
        setLogoutError(
          "Your security token expired and has been refreshed. Please click Sign out again.",
        );
      } else {
        setLogoutError(error?.message || "Unable to complete sign-out.");
      }
    } finally {
      setIsLoggingOut(false);
    }
  };

  return (
    <main>
      <h1>Timeline</h1>
      <p>Authenticated workspace shell (tasks will arrive in Phase 06.3).</p>
      <section aria-label="Account identity">
        <p>
          Signed in as <strong>{account?.email}</strong>
        </p>
        <p>Account ID: {account?.id}</p>
      </section>
      {logoutError ? <p role="alert">{logoutError}</p> : null}
      <button type="button" onClick={handleLogout} disabled={isLoggingOut}>
        {isLoggingOut ? "Signing out..." : "Sign out"}
      </button>
    </main>
  );
}
