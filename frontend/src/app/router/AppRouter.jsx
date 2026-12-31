import { Navigate, Route, Routes } from "react-router-dom";
import MyAccountPage from "../../features/account/MyAccountPage.jsx";
import AuthPage from "../../features/auth/AuthPage.jsx";
import EntryPage from "../../features/auth/EntryPage.jsx";
import SettingsPage from "../../features/settings/SettingsPage.jsx";
import TasksPage from "../../features/tasks/TasksPage.jsx";
import TimelinePage from "../../features/timeline/TimelinePage.jsx";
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
            <TimelinePage />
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
        path="/settings"
        element={
          <ProtectedRoute>
            <SettingsPage />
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
