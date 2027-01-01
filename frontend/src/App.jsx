import { useState } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import { AuthProvider } from "./app/providers/AuthProvider.jsx";
import { ReminderProvider } from "./app/providers/ReminderProvider.jsx";
import { ThemeProvider } from "./app/providers/ThemeProvider.jsx";
import { WorkspaceContextProvider } from "./app/providers/WorkspaceContextProvider.jsx";
import AppRouter from "./app/router/AppRouter.jsx";
import { createAppQueryClient } from "./services/queries/queryClient.js";

export function AppProviders({ children, queryClient: providedQueryClient }) {
  const [queryClient] = useState(
    () => providedQueryClient || createAppQueryClient(),
  );

  return (
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <WorkspaceContextProvider>
            <ReminderProvider>{children}</ReminderProvider>
          </WorkspaceContextProvider>
        </AuthProvider>
      </QueryClientProvider>
    </ThemeProvider>
  );
}

export default function App() {
  return (
    <AppProviders>
      <BrowserRouter>
        <AppRouter />
      </BrowserRouter>
    </AppProviders>
  );
}
