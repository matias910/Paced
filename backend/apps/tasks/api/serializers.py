"""Strict payload validators for Tasks API (`TaskCreate` and `TaskPatch`)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time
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
    TIMED_REMINDER_OFFSET_MINUTES,
    UNSET,
    TaskReminderIncompatibleError,
    TaskReminderInput,
    TaskScheduleInput,
    validate_schedule_reminder_compatibility,
)

MAX_TASK_REQUEST_BODY_BYTES = 16384
TASK_WRITE_ALLOWED_FIELDS = frozenset(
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
_HH_MM_RE = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])$")


@dataclass(frozen=True, slots=True)
class ValidatedTaskCreateInput:
    title: str
    description: str | None
    category_id: UUID | None
    priority: str | None
    effort: str | None
    schedule: TaskScheduleInput
    reminder: TaskReminderInput
    fingerprint_payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ValidatedTaskPatchInput:
    title: Any = UNSET
    description: Any = UNSET
    category_id: Any = UNSET
    priority: Any = UNSET
    effort: Any = UNSET
    schedule: Any = UNSET
    reminder: Any = UNSET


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


def _validate_reminder(
    raw_rem: Any, errors: dict[str, list[str]]
) -> TaskReminderInput | None:
    if not isinstance(raw_rem, dict):
        errors["reminder"] = ["Reminder must be a JSON object."]
        return None

    rem_mode = raw_rem.get("mode")
    if rem_mode == "off":
        unknown_rem = sorted(set(raw_rem.keys()) - {"mode"})
        if unknown_rem:
            for k in unknown_rem:
                errors[f"reminder.{k}"] = ["This field is not allowed."]
            return None
        return TaskReminderInput(mode="off")

    if rem_mode == "custom":
        unknown_rem = sorted(set(raw_rem.keys()) - {"mode", "timing"})
        if unknown_rem:
            for k in unknown_rem:
                errors[f"reminder.{k}"] = ["This field is not allowed."]
            return None
        timing = raw_rem.get("timing")
        if not isinstance(timing, dict):
            errors["reminder.timing"] = ["Reminder timing must be a JSON object."]
            return None
        t_kind = timing.get("kind")
        if t_kind == "timed":
            unknown_t = sorted(set(timing.keys()) - {"kind", "offset_minutes"})
            if unknown_t:
                for k in unknown_t:
                    errors[f"reminder.timing.{k}"] = ["This field is not allowed."]
                return None
            offset = timing.get("offset_minutes")
            if (
                isinstance(offset, bool)
                or not isinstance(offset, int)
                or offset not in TIMED_REMINDER_OFFSET_MINUTES
            ):
                errors["reminder.timing.offset_minutes"] = [
                    "Offset must be one of 0, 5, 15, 30, 60, or 1440 minutes."
                ]
                return None
            return TaskReminderInput(
                mode="custom",
                timing_kind="timed",
                offset_minutes=offset,
            )

        if t_kind == "all_day":
            unknown_t = sorted(set(timing.keys()) - {"kind", "local_time"})
            if unknown_t:
                for k in unknown_t:
                    errors[f"reminder.timing.{k}"] = ["This field is not allowed."]
                return None
            raw_time = timing.get("local_time")
            if not isinstance(raw_time, str) or not _HH_MM_RE.match(raw_time):
                errors["reminder.timing.local_time"] = [
                    "Local reminder time must be HH:MM (24-hour minute precision)."
                ]
                return None
            hh, mm = raw_time.split(":")
            return TaskReminderInput(
                mode="custom",
                timing_kind="all_day",
                local_time=time(int(hh), int(mm), 0),
            )

        errors["reminder.timing.kind"] = [
            "Reminder timing kind must be timed or all_day."
        ]
        return None

    errors["reminder.mode"] = ["Reminder mode must be off or custom."]
    return None


def _validate_optional_common_fields(
    data: dict[str, Any], errors: dict[str, list[str]]
) -> tuple[Any, Any, Any, Any, Any]:
    """Parse title, description, category_id, priority, effort if present in data."""
    v_title: Any = UNSET
    if "title" in data:
        raw_title = data["title"]
        if not isinstance(raw_title, str):
            errors["title"] = ["Title must be a string."]
        elif "\x00" in raw_title:
            errors["title"] = ["Title contains invalid characters."]
        else:
            trimmed = raw_title.strip()
            if not trimmed:
                errors["title"] = ["Title cannot be blank."]
            elif len(trimmed) > TASK_TITLE_MAX_LENGTH:
                errors["title"] = [
                    f"Title must be at most {TASK_TITLE_MAX_LENGTH} characters."
                ]
            else:
                v_title = trimmed

    v_desc: Any = UNSET
    if "description" in data:
        raw_desc = data["description"]
        if raw_desc is None:
            v_desc = None
        elif not isinstance(raw_desc, str):
            errors["description"] = ["Description must be a string or null."]
        elif "\x00" in raw_desc:
            errors["description"] = ["Description contains invalid characters."]
        elif len(raw_desc) > TASK_DESCRIPTION_MAX_LENGTH:
            errors["description"] = [
                f"Description must be at most {TASK_DESCRIPTION_MAX_LENGTH} characters."
            ]
        else:
            v_desc = raw_desc

    v_cat: Any = UNSET
    if "category_id" in data:
        raw_cat = data["category_id"]
        if raw_cat is None:
            v_cat = None
        elif not isinstance(raw_cat, str):
            errors["category_id"] = ["Category ID must be a valid UUID or null."]
        else:
            try:
                v_cat = UUID(raw_cat.strip())
            except ValueError:
                errors["category_id"] = ["Category ID must be a valid UUID or null."]

    v_prio: Any = UNSET
    if "priority" in data:
        raw_prio = data["priority"]
        if raw_prio is None:
            v_prio = None
        elif raw_prio in TASK_PRIORITY_VALUES:
            v_prio = str(raw_prio)
        else:
            errors["priority"] = ["Priority must be low, medium, high, or null."]

    v_eff: Any = UNSET
    if "effort" in data:
        raw_eff = data["effort"]
        if raw_eff is None:
            v_eff = None
        elif raw_eff in TASK_EFFORT_VALUES:
            v_eff = str(raw_eff)
        else:
            errors["effort"] = ["Effort must be low, medium, high, or null."]

    return v_title, v_desc, v_cat, v_prio, v_eff


def validate_task_create_payload(data: Any) -> ValidatedTaskCreateInput:
    """Strictly validate OpenAPI `TaskCreate` preserving omitted vs explicit-null."""
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    unknown_fields = sorted(set(data.keys()) - TASK_WRITE_ALLOWED_FIELDS)
    if unknown_fields:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown_fields}
        )

    errors: dict[str, list[str]] = {}
    if "title" not in data:
        errors["title"] = ["This field is required."]

    v_title, v_desc, v_cat, v_prio, v_eff = _validate_optional_common_fields(
        data, errors
    )

    validated_schedule: TaskScheduleInput | None = None
    if "schedule" not in data:
        errors["schedule"] = ["This field is required."]
    else:
        validated_schedule = _validate_schedule(data["schedule"], errors)

    validated_reminder: TaskReminderInput | None = None
    if "reminder" not in data:
        errors["reminder"] = ["This field is required."]
    else:
        if (
            isinstance(data["reminder"], dict)
            and data["reminder"].get("mode") == "custom"
            and validated_schedule is not None
            and validated_schedule.kind == "unscheduled"
        ):
            raise TaskReminderIncompatibleError(
                "Reminders cannot be configured on unscheduled tasks."
            )
        validated_reminder = _validate_reminder(data["reminder"], errors)

    if errors or validated_schedule is None or validated_reminder is None:
        raise drf_exceptions.ValidationError(errors)

    validate_schedule_reminder_compatibility(
        schedule_kind=validated_schedule.kind,
        reminder=validated_reminder,
    )

    # Preserve omitted vs explicit-null in idempotency fingerprint!
    fingerprint_payload: dict[str, Any] = {
        "title": v_title,
        "schedule": data["schedule"],
        "reminder": data["reminder"],
    }
    if "description" in data:
        fingerprint_payload["description"] = v_desc
    if "category_id" in data:
        fingerprint_payload["category_id"] = str(v_cat) if v_cat is not None else None
    if "priority" in data:
        fingerprint_payload["priority"] = v_prio
    if "effort" in data:
        fingerprint_payload["effort"] = v_eff

    return ValidatedTaskCreateInput(
        title=v_title,
        description=None if v_desc is UNSET else v_desc,
        category_id=None if v_cat is UNSET else v_cat,
        priority=None if v_prio is UNSET else v_prio,
        effort=None if v_eff is UNSET else v_eff,
        schedule=validated_schedule,
        reminder=validated_reminder,
        fingerprint_payload=fingerprint_payload,
    )


def validate_task_patch_payload(data: Any) -> ValidatedTaskPatchInput:
    """Strictly validate OpenAPI `TaskPatch` (`minProperties: 1`)."""
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Expected a JSON object."]}
        )

    if not data:
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["At least one field must be provided."]}
        )

    unknown_fields = sorted(set(data.keys()) - TASK_WRITE_ALLOWED_FIELDS)
    if unknown_fields:
        raise drf_exceptions.ValidationError(
            {field: ["This field is not allowed."] for field in unknown_fields}
        )

    errors: dict[str, list[str]] = {}
    v_title, v_desc, v_cat, v_prio, v_eff = _validate_optional_common_fields(
        data, errors
    )

    v_schedule: Any = UNSET
    if "schedule" in data:
        parsed_sched = _validate_schedule(data["schedule"], errors)
        if parsed_sched is not None:
            v_schedule = parsed_sched

    v_reminder: Any = UNSET
    if "reminder" in data:
        if (
            isinstance(data["reminder"], dict)
            and data["reminder"].get("mode") == "custom"
            and isinstance(v_schedule, TaskScheduleInput)
            and v_schedule.kind == "unscheduled"
        ):
            raise TaskReminderIncompatibleError(
                "Reminders cannot be configured on unscheduled tasks."
            )
        parsed_rem = _validate_reminder(data["reminder"], errors)
        if parsed_rem is not None:
            v_reminder = parsed_rem

    if errors:
        raise drf_exceptions.ValidationError(errors)

    return ValidatedTaskPatchInput(
        title=v_title,
        description=v_desc,
        category_id=v_cat,
        priority=v_prio,
        effort=v_eff,
        schedule=v_schedule,
        reminder=v_reminder,
    )
