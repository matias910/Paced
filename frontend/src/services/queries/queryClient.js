import { QueryClient } from "@tanstack/react-query";

export function accountQueryKey(ownerId, generation) {
  return ["account", ownerId, generation];
}

export function categoriesQueryKey(ownerId, generation) {
  return ["categories", ownerId, generation];
}

export function inboxQueryKey(ownerId, generation) {
  return ["inbox", ownerId, generation];
}

export function activitiesQueryKey(ownerId, generation) {
  return ["activities", ownerId, generation];
}

export function taskDetailQueryKey(ownerId, generation, taskId) {
  return ["task", ownerId, generation, taskId];
}

export function createAppQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        refetchOnWindowFocus: false,
        gcTime: 5 * 60 * 1000,
      },
      mutations: {
        retry: false,
      },
    },
  });
}
