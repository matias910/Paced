import { useState } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import { AuthProvider } from "./app/providers/AuthProvider.jsx";
import AppRouter from "./app/router/AppRouter.jsx";
import { createAppQueryClient } from "./services/queries/queryClient.js";

export function AppProviders({ children, queryClient: providedQueryClient }) {
  const [queryClient] = useState(
    () => providedQueryClient || createAppQueryClient(),
  );

  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>{children}</AuthProvider>
    </QueryClientProvider>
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
