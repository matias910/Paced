import { Navigate, Route, Routes } from "react-router-dom";
import MyAccountPage from "../../features/account/MyAccountPage.jsx";
import AuthPage from "../../features/auth/AuthPage.jsx";
import EntryPage from "../../features/auth/EntryPage.jsx";
import TimelineShellPage from "../../features/auth/TimelineShellPage.jsx";
import TasksPage from "../../features/tasks/TasksPage.jsx";
import ProtectedRoute from "./ProtectedRoute.jsx";

export default function AppRouter() {
  return (
    <Routes>
      <Route path="/" element={<EntryPage />} />
      <Route path="/auth" element={<AuthPage />} />
      <Route
        path="/timeline"
        element={
          <ProtectedRoute>
            <TimelineShellPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/tasks"
        element={
          <ProtectedRoute>
            <TasksPage />
          </ProtectedRoute>
        }
      />
      <Route
        path="/account"
        element={
          <ProtectedRoute>
            <MyAccountPage />
          </ProtectedRoute>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
