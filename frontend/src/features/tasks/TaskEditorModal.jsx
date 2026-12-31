import { useRef, useState } from "react";
import { X } from "@phosphor-icons/react";
import { useAuth } from "../../app/providers/AuthProvider.jsx";
import AlertBanner from "../../components/ui/AlertBanner.jsx";
import Button from "../../components/ui/Button.jsx";
import Input from "../../components/ui/Input.jsx";
import { bootstrapCsrf } from "../../services/api/authApi.js";
import { generateIdempotencyKey } from "../../services/api/categoriesApi.js";
import {
  isAuthenticationRequiredError,
  isCsrfFailedError,
  isNetworkOrUnavailableError,
} from "../../services/api/errors.js";
import { createTask } from "../../services/api/tasksApi.js";

export default function TaskEditorModal({
  isOpen,
  categories = [],
  onClose,
  onCreated,
}) {
  const { handleSessionExpired } = useAuth();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [priority, setPriority] = useState("");
  const [effort, setEffort] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const pendingKeyRef = useRef(null);
  const pendingSignatureRef = useRef(null);

  if (!isOpen) {
    return null;
  }

  const resetForm = () => {
    setTitle("");
    setDescription("");
    setCategoryId("");
    setPriority("");
    setEffort("");
    setFieldErrors({});
    setFormError(null);
    pendingKeyRef.current = null;
    pendingSignatureRef.current = null;
  };

  const handleClose = () => {
    if (isSubmitting) {
      return;
    }
    resetForm();
    onClose();
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (isSubmitting) {
      return;
    }

    const trimmedTitle = title.trim();
    const nextErrors = {};
    if (!trimmedTitle) {
      nextErrors.title = "Title is required.";
    } else if (trimmedTitle.length > 200) {
      nextErrors.title = "Title must be at most 200 characters.";
    }
    if (description.length > 2000) {
      nextErrors.description = "Description must be at most 2000 characters.";
    }
    if (Object.keys(nextErrors).length > 0) {
      setFieldErrors(nextErrors);
      return;
    }

    const signature = JSON.stringify({
      title: trimmedTitle,
      description,
      categoryId,
      priority,
      effort,
    });
    if (!pendingKeyRef.current || pendingSignatureRef.current !== signature) {
      pendingKeyRef.current = generateIdempotencyKey();
      pendingSignatureRef.current = signature;
    }

    setIsSubmitting(true);
    setFieldErrors({});
    setFormError(null);

    try {
      const created = await createTask({
        title: trimmedTitle,
        description: description || undefined,
        categoryId: categoryId || undefined,
        priority: priority || undefined,
        effort: effort || undefined,
        idempotencyKey: pendingKeyRef.current,
      });
      resetForm();
      onCreated(created);
    } catch (err) {
      if (isAuthenticationRequiredError(err)) {
        resetForm();
        handleSessionExpired();
        return;
      }
      if (isCsrfFailedError(err)) {
        bootstrapCsrf().catch(() => {});
        setFormError(
          "Your security token expired and has been refreshed. Please click Save task again.",
        );
        return;
      }
      if (isNetworkOrUnavailableError(err)) {
        setFormError(
          "Could not reach the server. Click Save task again to safely retry without duplicating.",
        );
        return;
      }

      pendingKeyRef.current = null;
      pendingSignatureRef.current = null;

      if (err?.details && typeof err.details === "object") {
        const mapped = {};
        for (const [k, msgs] of Object.entries(err.details)) {
          mapped[k] = Array.isArray(msgs) ? msgs[0] : String(msgs);
        }
        setFieldErrors(mapped);
        if (mapped.non_field_errors) {
          setFormError(mapped.non_field_errors);
        }
        return;
      }
      setFormError(err?.message || "Unable to create task.");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          handleClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="task-editor-title"
        className="flex w-full max-w-[480px] flex-col gap-5 rounded-[var(--radius-xl)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-6 shadow-[var(--shadow-high)]"
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex flex-col gap-1">
            <h2
              id="task-editor-title"
              className="m-0 text-[20px] leading-[28px] font-semibold text-[var(--color-text-primary)]"
            >
              New task
            </h2>
            <p className="m-0 text-[13px] leading-[18px] text-[var(--color-text-secondary)]">
              Saves as an unscheduled task in your Inbox.
            </p>
          </div>
          <button
            type="button"
            onClick={handleClose}
            disabled={isSubmitting}
            aria-label="Close task editor"
            className="flex h-[32px] w-[32px] cursor-pointer items-center justify-center rounded-[var(--radius-sm)] border-0 bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-bg-hover)] hover:text-[var(--color-text-primary)]"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <form
          onSubmit={handleSubmit}
          noValidate
          aria-label="Create task"
          className="flex flex-col gap-4"
        >
          {formError ? (
            <AlertBanner tone="error">{formError}</AlertBanner>
          ) : null}

          <Input
            id="task-title"
            label="Title"
            type="text"
            maxLength={200}
            placeholder="What needs to be done?"
            value={title}
            onChange={(e) => {
              setTitle(e.target.value);
              if (fieldErrors.title) {
                setFieldErrors((prev) => ({ ...prev, title: undefined }));
              }
            }}
            error={fieldErrors.title}
            disabled={isSubmitting}
          />

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="task-description"
              className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
            >
              Description
            </label>
            <textarea
              id="task-description"
              rows={3}
              maxLength={2000}
              placeholder="Optional notes or details"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              disabled={isSubmitting}
              className="w-full rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-2 text-[14px] leading-[20px] text-[var(--color-text-primary)] placeholder:text-[var(--color-text-muted)] focus:border-[var(--color-border-focus)] focus:outline-none"
            />
            {fieldErrors.description ? (
              <p
                role="alert"
                className="m-0 text-[12px] leading-[16px] font-medium text-[var(--color-status-error-text)]"
              >
                {fieldErrors.description}
              </p>
            ) : null}
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="task-category"
                className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
              >
                Category
              </label>
              <select
                id="task-category"
                value={categoryId}
                onChange={(e) => setCategoryId(e.target.value)}
                disabled={isSubmitting}
                className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="">Uncategorized</option>
                {categories.map((cat) => (
                  <option key={cat.id} value={cat.id}>
                    {cat.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="task-priority"
                className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
              >
                Priority
              </label>
              <select
                id="task-priority"
                value={priority}
                onChange={(e) => setPriority(e.target.value)}
                disabled={isSubmitting}
                className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="">None</option>
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
              </select>
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="task-effort"
                className="text-[13px] leading-[18px] font-medium text-[var(--color-text-primary)]"
              >
                Effort
              </label>
              <select
                id="task-effort"
                value={effort}
                onChange={(e) => setEffort(e.target.value)}
                disabled={isSubmitting}
                className="h-[40px] rounded-[var(--radius-sm)] border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-2.5 text-[14px] text-[var(--color-text-primary)]"
              >
                <option value="">None</option>
                <option value="low">Low</option>
                <option value="medium">Medium</option>
                <option value="high">High</option>
              </select>
            </div>
          </div>

          <div className="mt-1 flex items-center justify-end gap-3">
            <Button
              type="button"
              variant="secondary"
              onClick={handleClose}
              disabled={isSubmitting}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Saving..." : "Save task"}
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
