import { Link } from "react-router-dom";
import { AUTH_STATUS, useAuth } from "../../app/providers/AuthProvider.jsx";

export default function EntryPage() {
  const { status } = useAuth();

  return (
    <main>
      <h1>Paced</h1>
      <p>Personal task planner with scheduling, recurrence, and cloud sync.</p>
      <nav aria-label="Primary navigation">
        {status === AUTH_STATUS.AUTHENTICATED ? (
          <Link to="/timeline">Go to Timeline</Link>
        ) : (
          <Link to="/auth">Sign in or create an account</Link>
        )}
      </nav>
    </main>
  );
}
