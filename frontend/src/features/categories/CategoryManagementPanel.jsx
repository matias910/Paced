import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import Input from "../../components/ui/Input.jsx";
import { bootstrapCsrf } from "../../services/api/authApi.js";
import {
  createCategory,
  generateIdempotencyKey,
  listCategories,
} from "../../services/api/categoriesApi.js";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
  isNetworkOrUnavailableError,
} from "../../services/api/errors.js";
import { categoriesQueryKey } from "../../services/queries/queryClient.js";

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

  const [nameInput, setNameInput] = useState("");
  const [inputError, setInputError] = useState(null);
  const [submitError, setSubmitError] = useState(null);
  const [isCreating, setIsCreating] = useState(false);

  // Maintain one Idempotency-Key per logical create attempt so an uncertain
  // network retry replays safely while a new/edited submission uses a new key.
  const pendingKeyRef = useRef(null);
  const pendingPayloadRef = useRef(null);

  const queryKey = categoriesQueryKey(account?.id, authGeneration);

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
      await queryClient.invalidateQueries({ queryKey });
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
        // Keep pendingKeyRef intact so user retry replays idempotently.
        setSubmitError(
          "Could not reach the server. Your category may or may not have been saved — click Add category to safely retry.",
        );
        return;
      }

      // Known 4xx validation or conflict error: reset idempotency key for next logical edit.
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
          {categories.map((category) => (
            <li
              key={category.id}
              className="flex items-center justify-between gap-3 px-4 py-3 text-[14px] leading-[20px] text-[var(--color-text-primary)]"
            >
              <span className="truncate font-medium">{category.name}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
