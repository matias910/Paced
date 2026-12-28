import { useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { AUTH_STATUS, useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import { resolveSafeReturnPath } from "../../utils/safeRedirect.js";
import AuthLayout from "./AuthLayout.jsx";
import LoginForm from "./LoginForm.jsx";
import RecoveryFlow from "./RecoveryFlow.jsx";
import RegisterForm from "./RegisterForm.jsx";

export default function AuthPage() {
  const { status, logoutNotice } = useAuth();
  const [mode, setMode] = useState("login");
  const location = useLocation();
  const navigate = useNavigate();

  const returnTo = resolveSafeReturnPath(location.state?.returnTo);

  if (status === AUTH_STATUS.INITIALIZING) {
    return (
      <AuthLayout>
        <p
          role="status"
          className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]"
        >
          Verifying your session...
        </p>
      </AuthLayout>
    );
  }

  if (status === AUTH_STATUS.AUTHENTICATED) {
    return <Navigate to={returnTo} replace />;
  }

  const handleAuthSuccess = () => {
    navigate(returnTo, { replace: true });
  };

  return (
    <AuthLayout>
      <div className="flex flex-col gap-4">
        {logoutNotice ? (
          <AlertBanner tone="warning" role="status">
            {logoutNotice}
          </AlertBanner>
        ) : null}

        {mode === "login" ? (
          <LoginForm
            onSuccess={handleAuthSuccess}
            onSwitchToRegister={() => setMode("register")}
            onSwitchToRecovery={() => setMode("recovery")}
          />
        ) : mode === "register" ? (
          <RegisterForm
            onSuccess={handleAuthSuccess}
            onSwitchToLogin={() => setMode("login")}
          />
        ) : (
          <RecoveryFlow onBackToLogin={() => setMode("login")} />
        )}
      </div>
    </AuthLayout>
  );
}
