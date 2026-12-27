import { useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { AUTH_STATUS, useAuth } from "../../app/providers/AuthProvider.jsx";
import { resolveSafeReturnPath } from "../../utils/safeRedirect.js";
import LoginForm from "./LoginForm.jsx";
import RegisterForm from "./RegisterForm.jsx";

export default function AuthPage() {
  const { status, unavailableError, logoutNotice, verifySession } = useAuth();
  const [mode, setMode] = useState("login");
  const location = useLocation();
  const navigate = useNavigate();

  const returnTo = resolveSafeReturnPath(location.state?.returnTo);

  if (status === AUTH_STATUS.INITIALIZING) {
    return (
      <main>
        <p role="status">Verifying your session...</p>
      </main>
    );
  }

  if (status === AUTH_STATUS.AUTHENTICATED) {
    return <Navigate to={returnTo} replace />;
  }

  const handleAuthSuccess = () => {
    navigate(returnTo, { replace: true });
  };

  return (
    <main>
      <h1>
        {mode === "login" ? "Sign in to Paced" : "Create your Paced account"}
      </h1>

      {status === AUTH_STATUS.UNAVAILABLE ? (
        <section aria-label="Backend status">
          <p role="alert">
            {unavailableError?.message ||
              "Unable to verify your existing session with the server."}
          </p>
          <button
            type="button"
            onClick={() => verifySession({ silent: false })}
          >
            Retry session check
          </button>
        </section>
      ) : null}

      {logoutNotice ? <p role="status">{logoutNotice}</p> : null}

      <div role="tablist" aria-label="Authentication mode">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "login"}
          onClick={() => setMode("login")}
        >
          Sign in
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "register"}
          onClick={() => setMode("register")}
        >
          Register
        </button>
      </div>

      {mode === "login" ? (
        <LoginForm onSuccess={handleAuthSuccess} />
      ) : (
        <RegisterForm onSuccess={handleAuthSuccess} />
      )}
    </main>
  );
}
