import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import Input from "../../components/ui/Input.jsx";
import { bootstrapCsrf } from "../../services/api/authApi.js";
import {
  createCategory,
  deleteCategory,
  generateIdempotencyKey,
  listCategories,
  renameCategory,
} from "../../services/api/categoriesApi.js";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
  isNetworkOrUnavailableError,
} from "../../services/api/errors.js";
import {
  activitiesQueryKey,
  categoriesQueryKey,
  inboxQueryKey,
} from "../../services/queries/queryClient.js";

function validateCategoryNameInput(rawValue) {
  const trimmed = rawValue.trim();
  if (!trimmed) {
    return "Category name is required.";
  }
  if (trimmed.length > 50) {
    return "Category name must be at most 50 characters.";
  }
  if (trimmed.toLowerCase() === "uncategorized") {
    return '"Uncategorized" is a reserved name and cannot be used.';
  }
  return null;
}

export default function CategoryManagementPanel() {
  const { account, authGeneration, handleSessionExpired } = useAuth();
  const queryClient = useQueryClient();

  // Create state
  const [nameInput, setNameInput] = useState("");
  const [inputError, setInputError] = useState(null);
  const [submitError, setSubmitError] = useState(null);
  const [isCreating, setIsCreating] = useState(false);

  // Rename state
  const [editingCategory, setEditingCategory] = useState(null);
  const [editNameInput, setEditNameInput] = useState("");
  const [editError, setEditError] = useState(null);
  const [isRenaming, setIsRenaming] = useState(false);

  // Delete confirmation modal state
  const [deletingCategory, setDeletingCategory] = useState(null);
  const [deleteError, setDeleteError] = useState(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const pendingKeyRef = useRef(null);
  const pendingPayloadRef = useRef(null);
  const pendingDeleteKeyRef = useRef(null);
  const pendingDeleteTargetRef = useRef(null);

  const queryKey = categoriesQueryKey(account?.id, authGeneration);
  const activitiesKey = activitiesQueryKey(account?.id, authGeneration);
  const inboxKey = inboxQueryKey(account?.id, authGeneration);

  const {
    data: categories = [],
    isPending,
    isError,
    error: listError,
    refetch,
  } = useQuery({
    queryKey,
    enabled: Boolean(account?.id),
    queryFn: async ({ signal }) => {
      try {
        return await listCategories({ signal });
      } catch (err) {
        if (isAuthenticationRequiredError(err)) {
          handleSessionExpired();
        }
        throw err;
      }
    },
  });

  const handleNameChange = (event) => {
    const nextValue = event.target.value;
    setNameInput(nextValue);
    if (inputError) {
      setInputError(null);
    }
    if (submitError) {
      setSubmitError(null);
    }
    if (pendingPayloadRef.current !== nextValue.trim()) {
      pendingKeyRef.current = null;
      pendingPayloadRef.current = null;
    }
  };

  const handleCreateSubmit = async (event) => {
    event.preventDefault();
    if (isCreating) {
      return;
    }

    const validationError = validateCategoryNameInput(nameInput);
    if (validationError) {
      setInputError(validationError);
      return;
    }

    const trimmed = nameInput.trim();
    if (!pendingKeyRef.current || pendingPayloadRef.current !== trimmed) {
      pendingKeyRef.current = generateIdempotencyKey();
      pendingPayloadRef.current = trimmed;
    }

    setIsCreating(true);
    setInputError(null);
    setSubmitError(null);

    try {
      await createCategory({
        name: trimmed,
        idempotencyKey: pendingKeyRef.current,
      });
      pendingKeyRef.current = null;
      pendingPayloadRef.current = null;
      setNameInput("");
      await Promise.all([
        queryClient.invalidateQueries({ queryKey }),
        queryClient.invalidateQueries({ queryKey: activitiesKey }),
        queryClient.invalidateQueries({ queryKey: inboxKey }),
        queryClient.invalidateQueries({ queryKey: ["timeline", account?.id] }),
        queryClient.invalidateQueries({ queryKey: ["overview", account?.id] }),
        queryClient.invalidateQueries({ queryKey: ["overdue", account?.id] }),
      ]);
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        pendingKeyRef.current = null;
        pendingPayloadRef.current = null;
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setSubmitError(
          "Your security token expired and has been refreshed. Please try creating the category again.",
        );
        return;
      }
      if (isNetworkOrUnavailableError(err)) {
        setSubmitError(
          "Could not reach the server. Your category may or may not have been saved — click Add category to safely retry.",
        );
        return;
      }

      pendingKeyRef.current = null;
      pendingPayloadRef.current = null;

      if (err?.details?.name) {
        const msg = Array.isArray(err.details.name)
          ? err.details.name[0]
          : String(err.details.name);
        setInputError(msg);
        return;
      }
      setSubmitError(err?.message || "Unable to create category.");
    } finally {
      setIsCreating(false);
    }
  };

  const startRename = (category) => {
    setEditingCategory(category);
    setEditNameInput(category.name);
    setEditError(null);
    setSubmitError(null);
  };

  const cancelRename = () => {
    if (isRenaming) {
      return;
    }
    setEditingCategory(null);
    setEditNameInput("");
    setEditError(null);
  };

  const handleRenameSubmit = async (event) => {
    event.preventDefault();
    if (!editingCategory || isRenaming) {
      return;
    }

    const validationError = validateCategoryNameInput(editNameInput);
    if (validationError) {
      setEditError(validationError);
      return;
    }

    setIsRenaming(true);
    setEditError(null);
    setSubmitError(null);

    try {
      await renameCategory({
        categoryId: editingCategory.id,
        name: editNameInput.trim(),
        expectedVersion: editingCategory.version,
      });
      setEditingCategory(null);
      setEditNameInput("");
      await Promise.all([
        queryClient.invalidateQueries({ queryKey }),
        queryClient.invalidateQueries({ queryKey: activitiesKey }),
        queryClient.invalidateQueries({ queryKey: inboxKey }),
        queryClient.invalidateQueries({ queryKey: ["timeline", account?.id] }),
        queryClient.invalidateQueries({ queryKey: ["overview", account?.id] }),
        queryClient.invalidateQueries({ queryKey: ["overdue", account?.id] }),
      ]);
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setEditError(
          "Your security token expired and has been refreshed. Please try saving again.",
        );
        return;
      }
      if (err?.code === "VERSION_CONFLICT") {
        setEditError(
          "This category was updated elsewhere. The list has been refreshed — please review and try again.",
        );
        setEditingCategory(null);
        setSubmitError(
          "This category was updated elsewhere. The list has been refreshed.",
        );
        await Promise.all([
          queryClient.invalidateQueries({ queryKey }),
          queryClient.invalidateQueries({ queryKey: activitiesKey }),
          queryClient.invalidateQueries({ queryKey: inboxKey }),
        ]);
        return;
      }
      if (err?.code === "RESOURCE_NOT_FOUND") {
        setEditingCategory(null);
        setSubmitError("This category no longer exists.");
        await Promise.all([
          queryClient.invalidateQueries({ queryKey }),
          queryClient.invalidateQueries({ queryKey: activitiesKey }),
          queryClient.invalidateQueries({ queryKey: inboxKey }),
        ]);
        return;
      }
      if (err?.details?.name) {
        const msg = Array.isArray(err.details.name)
          ? err.details.name[0]
          : String(err.details.name);
        setEditError(msg);
        return;
      }
      setEditError(err?.message || "Unable to rename category.");
    } finally {
      setIsRenaming(false);
    }
  };

  const openDeleteDialog = (category) => {
    setDeletingCategory(category);
    setDeleteError(null);
    pendingDeleteKeyRef.current = null;
    pendingDeleteTargetRef.current = null;
  };

  const closeDeleteDialog = () => {
    if (isDeleting) {
      return;
    }
    setDeletingCategory(null);
    setDeleteError(null);
    pendingDeleteKeyRef.current = null;
    pendingDeleteTargetRef.current = null;
  };

  const handleConfirmDelete = async () => {
    if (!deletingCategory || isDeleting) {
      return;
    }

    const targetSignature = `${deletingCategory.id}:${deletingCategory.version}`;
    if (
      !pendingDeleteKeyRef.current ||
      pendingDeleteTargetRef.current !== targetSignature
    ) {
      pendingDeleteKeyRef.current = generateIdempotencyKey();
      pendingDeleteTargetRef.current = targetSignature;
    }

    setIsDeleting(true);
    setDeleteError(null);

    try {
      await deleteCategory({
        categoryId: deletingCategory.id,
        expectedVersion: deletingCategory.version,
        idempotencyKey: pendingDeleteKeyRef.current,
      });
      pendingDeleteKeyRef.current = null;
      pendingDeleteTargetRef.current = null;
      if (editingCategory?.id === deletingCategory.id) {
        setEditingCategory(null);
      }
      setDeletingCategory(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey }),
        queryClient.invalidateQueries({ queryKey: activitiesKey }),
        queryClient.invalidateQueries({ queryKey: inboxKey }),
        queryClient.invalidateQueries({ queryKey: ["timeline", account?.id] }),
        queryClient.invalidateQueries({ queryKey: ["overview", account?.id] }),
        queryClient.invalidateQueries({ queryKey: ["overdue", account?.id] }),
      ]);
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setDeleteError(
          "Your security token expired and has been refreshed. Click Delete category again to confirm.",
        );
        return;
      }
      if (isNetworkOrUnavailableError(err)) {
        // Keep pendingDeleteKeyRef intact so retry replays idempotently.
        setDeleteError(
          "Could not reach the server. Click Delete category again to safely retry.",
        );
        return;
      }

      pendingDeleteKeyRef.current = null;
      pendingDeleteTargetRef.current = null;

      if (err?.code === "VERSION_CONFLICT") {
        setDeleteError(
          "This category was modified elsewhere. Close this dialog and review the refreshed list.",
        );
        await Promise.all([
          queryClient.invalidateQueries({ queryKey }),
          queryClient.invalidateQueries({ queryKey: activitiesKey }),
          queryClient.invalidateQueries({ queryKey: inboxKey }),
        ]);
        return;
      }
      if (err?.code === "RESOURCE_NOT_FOUND") {
        setDeletingCategory(null);
        await Promise.all([
          queryClient.invalidateQueries({ queryKey }),
          queryClient.invalidateQueries({ queryKey: activitiesKey }),
          queryClient.invalidateQueries({ queryKey: inboxKey }),
        ]);
        return;
      }
      setDeleteError(err?.message || "Unable to delete category.");
    } finally {
      setIsDeleting(false);
    }
  };

  return (
    <section
      aria-labelledby="categories-panel-heading"
      className="flex flex-col gap-5 rounded-[var(--radius-lg)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-low)]"
    >
      <div className="flex flex-col gap-1">
        <h2
          id="categories-panel-heading"
          className="m-0 text-[18px] leading-[26px] font-semibold text-[var(--color-text-primary)]"
        >
          Categories
        </h2>
        <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
          Organize your tasks into personal categories. Tasks without a category
          appear under Uncategorized.
        </p>
      </div>

      <form
        onSubmit={handleCreateSubmit}
        noValidate
        aria-label="Create category"
        className="flex flex-col gap-3 sm:flex-row sm:items-start"
      >
        <div className="flex-1">
          <Input
            id="new-category-name"
            label="Category name"
            type="text"
            maxLength={50}
            placeholder="e.g. Deep Work, Personal, Health"
            value={nameInput}
            onChange={handleNameChange}
            error={inputError}
            disabled={isCreating}
          />
        </div>
        <div className="sm:pt-[26px]">
          <Button type="submit" disabled={isCreating}>
            {isCreating ? "Adding..." : "Add category"}
          </Button>
        </div>
      </form>

      {submitError ? (
        <AlertBanner tone="error">{submitError}</AlertBanner>
      ) : null}

      {isPending ? (
        <p
          role="status"
          className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]"
        >
          Loading categories...
        </p>
      ) : isError ? (
        <div className="flex flex-col gap-3">
          <AlertBanner tone="error">
            {listError?.message ||
              "Unable to load your categories right now. Please try again."}
          </AlertBanner>
          <div>
            <Button variant="secondary" onClick={() => refetch()}>
              Retry
            </Button>
          </div>
        </div>
      ) : categories.length === 0 ? (
        <div className="rounded-[var(--radius-md)] border border-dashed border-[var(--color-border-default)] p-5 text-center">
          <p className="m-0 text-[14px] leading-[20px] font-medium text-[var(--color-text-primary)]">
            No categories yet
          </p>
          <p className="m-0 mt-1 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
            Create your first category above to organize upcoming tasks.
          </p>
        </div>
      ) : (
        <ul
          aria-label="Owned categories"
          className="m-0 flex list-none flex-col divide-y divide-[var(--color-border-default)] rounded-[var(--radius-md)] border border-[var(--color-border-default)] p-0"
        >
          {categories.map((category) => {
            const isEditing = editingCategory?.id === category.id;
            return (
              <li
                key={category.id}
                className="flex flex-col gap-2 px-4 py-3 text-[14px] leading-[20px] text-[var(--color-text-primary)]"
              >
                {isEditing ? (
                  <form
                    onSubmit={handleRenameSubmit}
                    noValidate
                    aria-label={`Rename ${category.name}`}
                    className="flex flex-col gap-2"
                  >
                    <Input
                      id={`edit-category-${category.id}`}
                      label="New category name"
                      type="text"
                      maxLength={50}
                      value={editNameInput}
                      onChange={(e) => {
                        setEditNameInput(e.target.value);
                        if (editError) {
                          setEditError(null);
                        }
                      }}
                      error={editError}
                      disabled={isRenaming}
                    />
                    <div className="flex items-center gap-2">
                      <Button type="submit" disabled={isRenaming}>
                        {isRenaming ? "Saving..." : "Save"}
                      </Button>
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={cancelRename}
                        disabled={isRenaming}
                      >
                        Cancel
                      </Button>
                    </div>
                  </form>
                ) : (
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium">
                      {category.name}
                    </span>
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        onClick={() => startRename(category)}
                        className="cursor-pointer rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-transparent px-2.5 py-1 text-[12px] leading-[16px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-bg-hover)]"
                      >
                        Rename
                      </button>
                      <button
                        type="button"
                        onClick={() => openDeleteDialog(category)}
                        className="cursor-pointer rounded-[var(--radius-sm)] border-0 bg-[var(--color-status-error-bg)] px-2.5 py-1 text-[12px] leading-[16px] font-medium text-[var(--color-status-error-text)] hover:opacity-90"
                      >
                        Delete
                      </button>
                    </div>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {deletingCategory ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              closeDeleteDialog();
            }
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-category-title"
            className="flex w-full max-w-[400px] flex-col gap-4 rounded-[var(--radius-xl)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
          >
            <div className="flex flex-col gap-1.5">
              <h3
                id="delete-category-title"
                className="m-0 text-[18px] leading-[26px] font-semibold text-[var(--color-text-primary)]"
              >
                Delete category?
              </h3>
              <p className="m-0 text-[14px] leading-[20px] text-[var(--color-text-secondary)]">
                Delete <strong>{deletingCategory.name}</strong>? This
                permanently removes the category and moves any tasks in it to No
                category.
              </p>
            </div>

            {deleteError ? (
              <AlertBanner tone="error">{deleteError}</AlertBanner>
            ) : null}

            <div className="flex items-center justify-end gap-3">
              <Button
                type="button"
                variant="secondary"
                onClick={closeDeleteDialog}
                disabled={isDeleting}
              >
                Cancel
              </Button>
              <button
                type="button"
                onClick={handleConfirmDelete}
                disabled={isDeleting}
                className="inline-flex h-[40px] cursor-pointer items-center justify-center rounded-[var(--radius-md)] border-0 bg-[var(--color-status-error-bg)] px-4 text-[14px] leading-[20px] font-medium text-[var(--color-status-error-text)] transition-opacity duration-150 hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isDeleting ? "Deleting..." : "Delete category"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
