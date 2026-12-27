import { Navigate, useLocation } from "react-router-dom";
import { AUTH_STATUS, useAuth } from "../providers/AuthProvider.jsx";
import { resolveSafeReturnPath } from "../../utils/safeRedirect.js";

export default function ProtectedRoute({ children }) {
  const { status, unavailableError, verifySession } = useAuth();
  const location = useLocation();

  if (status === AUTH_STATUS.INITIALIZING) {
    return (
      <main>
        <p role="status">Verifying your session...</p>
      </main>
    );
  }

  if (status === AUTH_STATUS.UNAVAILABLE) {
    return (
      <main>
        <h1>Unable to verify session</h1>
        <p role="alert">
          {unavailableError?.message ||
            "The server could not be reached. Your session status is unknown."}
        </p>
        <button type="button" onClick={() => verifySession({ silent: false })}>
          Retry verification
        </button>
      </main>
    );
  }

  if (status !== AUTH_STATUS.AUTHENTICATED) {
    const safeReturnTo = resolveSafeReturnPath(location.pathname);
    return <Navigate to="/auth" replace state={{ returnTo: safeReturnTo }} />;
  }

  return children;
}
