"""Strict payload validators for Tasks API endpoints (`TaskCreate`)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from datetime import timezone as dt_timezone
from typing import Any
from uuid import UUID

from rest_framework import exceptions as drf_exceptions

from apps.tasks.services import (
    MAX_TIMED_DURATION,
    TASK_DESCRIPTION_MAX_LENGTH,
    TASK_EFFORT_VALUES,
    TASK_PRIORITY_VALUES,
    TASK_TITLE_MAX_LENGTH,
    TaskReminderIncompatibleError,
    TaskScheduleInput,
)

MAX_TASK_REQUEST_BODY_BYTES = 16384
TASK_CREATE_ALLOWED_FIELDS = frozenset(
    {
        "title",
        "description",
        "category_id",
        "priority",
        "effort",
        "schedule",
        "reminder",
    }
)


@dataclass(frozen=True, slots=True)
class ValidatedTaskCreateInput:
    title: str
    description: str | None
    category_id: UUID | None
    priority: str | None
    effort: str | None
    schedule: TaskScheduleInput
    fingerprint_payload: dict[str, Any]


def enforce_bounded_task_body(request: Any) -> None:
    django_request = getattr(request, "_request", request)
    body = getattr(django_request, "body", b"")
    if isinstance(body, (bytes, bytearray)) and len(body) > MAX_TASK_REQUEST_BODY_BYTES:
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body exceeds the maximum allowed size."]}
        )


def _parse_iso_datetime(
    raw: Any, field: str, errors: dict[str, list[str]]
) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        errors[field] = ["Must be a valid ISO-8601 date-time with timezone offset."]
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        errors[field] = ["Must be a valid ISO-8601 date-time with timezone offset."]
        return None
    if parsed.tzinfo is None:
        errors[field] = ["Timestamp must include a timezone offset or Z."]
        return None
    return parsed.astimezone(dt_timezone.utc)


def _validate_schedule(
    raw_schedule: Any, errors: dict[str, list[str]]
) -> TaskScheduleInput | None:
    if not isinstance(raw_schedule, dict):
        errors["schedule"] = ["Schedule must be a JSON object."]
        return None

    kind = raw_schedule.get("kind")
    if kind == "unscheduled":
        unknown = sorted(set(raw_schedule.keys()) - {"kind"})
        if unknown:
            for k in unknown:
                errors[f"schedule.{k}"] = ["This field is not allowed."]
            return None
        return TaskScheduleInput(kind="unscheduled")

    if kind == "all_day":
        unknown = sorted(set(raw_schedule.keys()) - {"kind", "date"})
        if unknown:
            for k in unknown:
                errors[f"schedule.{k}"] = ["This field is not allowed."]
            return None
        raw_date = raw_schedule.get("date")
        if not isinstance(raw_date, str) or len(raw_date) != 10:
            errors["schedule.date"] = ["Must be a valid YYYY-MM-DD date."]
            return None
        try:
            parsed_date = date.fromisoformat(raw_date)
        except ValueError:
            errors["schedule.date"] = ["Must be a valid YYYY-MM-DD date."]
            return None
        return TaskScheduleInput(kind="all_day", all_day_date=parsed_date)

    if kind == "timed":
        unknown = sorted(set(raw_schedule.keys()) - {"kind", "start_at", "due_at"})
        if unknown:
            for k in unknown:
                errors[f"schedule.{k}"] = ["This field is not allowed."]
            return None
        start_dt = _parse_iso_datetime(
            raw_schedule.get("start_at"), "schedule.start_at", errors
        )
        due_dt = _parse_iso_datetime(
            raw_schedule.get("due_at"), "schedule.due_at", errors
        )
        if start_dt is not None and due_dt is not None:
            if due_dt <= start_dt:
                errors["schedule.due_at"] = ["End time must be after start time."]
                return None
            if (due_dt - start_dt) > MAX_TIMED_DURATION:
                errors["schedule.due_at"] = [
                    "Timed task duration must not exceed 23 hours 59 minutes."
                ]
                return None
            return TaskScheduleInput(kind="timed", start_at=start_dt, due_at=due_dt)
        return None

    errors["schedule.kind"] = ["Schedule kind must be unscheduled, all_day, or timed."]
    return None


def validate_task_create_payload(data: Any) -> ValidatedTaskCreateInput:
    """Strictly validate OpenAPI `TaskCreate` preserving omitted vs explicit-null."""
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown_fields = sorted(set(data.keys()) - TASK_CREATE_ALLOWED_FIELDS)
    if unknown_fields:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown_fields}
        )

    errors: dict[str, list[str]] = {}
    fingerprint_payload: dict[str, Any] = {}

    # 1. title (required)
    raw_title = data.get("title")
    validated_title = ""
    if "title" not in data:
        errors["title"] = ["This field is required."]
    elif not isinstance(raw_title, str):
        errors["title"] = ["Title must be a string."]
    elif "\x00" in raw_title:
        errors["title"] = ["Title contains invalid characters."]
    else:
        trimmed_title = raw_title.strip()
        if not trimmed_title:
            errors["title"] = ["Title cannot be blank."]
        elif len(trimmed_title) > TASK_TITLE_MAX_LENGTH:
            errors["title"] = [
                f"Title must be at most {TASK_TITLE_MAX_LENGTH} characters."
            ]
        else:
            validated_title = trimmed_title
            fingerprint_payload["title"] = validated_title

    # 2. description (optional; distinguish omitted vs explicit null in fingerprint)
    validated_description: str | None = None
    if "description" in data:
        raw_desc = data["description"]
        if raw_desc is None:
            validated_description = None
            fingerprint_payload["description"] = None
        elif not isinstance(raw_desc, str):
            errors["description"] = ["Description must be a string or null."]
        elif "\x00" in raw_desc:
            errors["description"] = ["Description contains invalid characters."]
        elif len(raw_desc) > TASK_DESCRIPTION_MAX_LENGTH:
            errors["description"] = [
                f"Description must be at most {TASK_DESCRIPTION_MAX_LENGTH} characters."
            ]
        else:
            validated_description = raw_desc
            fingerprint_payload["description"] = raw_desc

    # 3. category_id (optional; distinguish omitted vs explicit null in fingerprint)
    validated_category_id: UUID | None = None
    if "category_id" in data:
        raw_cat = data["category_id"]
        if raw_cat is None:
            validated_category_id = None
            fingerprint_payload["category_id"] = None
        elif not isinstance(raw_cat, str):
            errors["category_id"] = ["Category ID must be a valid UUID or null."]
        else:
            try:
                validated_category_id = UUID(raw_cat.strip())
                fingerprint_payload["category_id"] = str(validated_category_id)
            except ValueError:
                errors["category_id"] = ["Category ID must be a valid UUID or null."]

    # 4. priority (optional; distinguish omitted vs explicit null)
    validated_priority: str | None = None
    if "priority" in data:
        raw_prio = data["priority"]
        if raw_prio is None:
            validated_priority = None
            fingerprint_payload["priority"] = None
        elif raw_prio in TASK_PRIORITY_VALUES:
            validated_priority = str(raw_prio)
            fingerprint_payload["priority"] = validated_priority
        else:
            errors["priority"] = ["Priority must be low, medium, high, or null."]

    # 5. effort (optional; distinguish omitted vs explicit null)
    validated_effort: str | None = None
    if "effort" in data:
        raw_eff = data["effort"]
        if raw_eff is None:
            validated_effort = None
            fingerprint_payload["effort"] = None
        elif raw_eff in TASK_EFFORT_VALUES:
            validated_effort = str(raw_eff)
            fingerprint_payload["effort"] = validated_effort
        else:
            errors["effort"] = ["Effort must be low, medium, high, or null."]

    # 6. schedule (required)
    validated_schedule: TaskScheduleInput | None = None
    if "schedule" not in data:
        errors["schedule"] = ["This field is required."]
    else:
        validated_schedule = _validate_schedule(data["schedule"], errors)
        if validated_schedule is not None:
            fingerprint_payload["schedule"] = data["schedule"]

    # 7. reminder (required; T03 supports mode="off", rejects custom on unscheduled)
    if "reminder" not in data:
        errors["reminder"] = ["This field is required."]
    else:
        raw_rem = data["reminder"]
        if not isinstance(raw_rem, dict):
            errors["reminder"] = ["Reminder must be a JSON object."]
        else:
            rem_mode = raw_rem.get("mode")
            if rem_mode == "off":
                unknown_rem = sorted(set(raw_rem.keys()) - {"mode"})
                if unknown_rem:
                    for k in unknown_rem:
                        errors[f"reminder.{k}"] = ["This field is not allowed."]
                else:
                    fingerprint_payload["reminder"] = {"mode": "off"}
            elif rem_mode == "custom":
                if (
                    validated_schedule is not None
                    and validated_schedule.kind == "unscheduled"
                ):
                    raise TaskReminderIncompatibleError(
                        "Reminders cannot be configured on unscheduled tasks."
                    )
                errors["reminder.mode"] = [
                    "Custom reminders are not yet enabled in this milestone."
                ]
            else:
                errors["reminder.mode"] = ["Reminder mode must be off or custom."]

    if errors or validated_schedule is None:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedTaskCreateInput(
        title=validated_title,
        description=validated_description,
        category_id=validated_category_id,
        priority=validated_priority,
        effort=validated_effort,
        schedule=validated_schedule,
        fingerprint_payload=fingerprint_payload,
    )
