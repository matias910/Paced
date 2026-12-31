import { apiRequest } from "./client.js";

export function generateIdempotencyKey() {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

export async function listCategories({ signal } = {}) {
  const data = await apiRequest("/categories/", {
    method: "GET",
    signal,
  });
  return Array.isArray(data?.results) ? data.results : [];
}

export async function createCategory({ name, idempotencyKey, signal }) {
  return apiRequest("/categories/", {
    method: "POST",
    headers: {
      "Idempotency-Key": idempotencyKey,
    },
    body: { name },
    signal,
  });
}

export async function renameCategory({
  categoryId,
  name,
  expectedVersion,
  signal,
}) {
  return apiRequest(`/categories/${categoryId}/`, {
    method: "PATCH",
    headers: {
      "X-Expected-Version": String(expectedVersion),
    },
    body: { name },
    signal,
  });
}

export async function deleteCategory({
  categoryId,
  expectedVersion,
  idempotencyKey,
  signal,
}) {
  return apiRequest(`/categories/${categoryId}/`, {
    method: "DELETE",
    headers: {
      "X-Expected-Version": String(expectedVersion),
      "Idempotency-Key": idempotencyKey,
    },
    signal,
  });
}
