"""Strict OpenAPI request validators for R02 recurrence endpoints."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, time
from typing import Any
from uuid import UUID

from rest_framework import exceptions as drf_exceptions

from apps.reminders.models import TIMED_REMINDER_OFFSET_MINUTES
from apps.tasks.models import TASK_EFFORT_VALUES, TASK_PRIORITY_VALUES
from apps.tasks.recurrence.services import PatternInput, RuleInput
from apps.tasks.services import (
    TASK_DESCRIPTION_MAX_LENGTH,
    TASK_TITLE_MAX_LENGTH,
    TaskReminderInput,
)


def _reject_unknown_fields(data: dict[str, Any], allowed: frozenset[str]) -> None:
    unknown = sorted(set(data.keys()) - allowed)
    if unknown:
        raise drf_exceptions.ValidationError(
            {k: ["This field is not allowed."] for k in unknown}
        )


def _parse_title(raw: Any) -> str:
    if not isinstance(raw, str) or "\x00" in raw:
        raise drf_exceptions.ValidationError({"title": ["Title must be a string."]})
    trimmed = raw.strip()
    if not trimmed:
        raise drf_exceptions.ValidationError({"title": ["Title cannot be blank."]})
    if len(trimmed) > TASK_TITLE_MAX_LENGTH:
        raise drf_exceptions.ValidationError(
            {"title": [f"Title must be at most {TASK_TITLE_MAX_LENGTH} characters."]}
        )
    return trimmed


def _parse_description(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or "\x00" in raw:
        raise drf_exceptions.ValidationError(
            {"description": ["Description must be a string or null."]}
        )
    if len(raw) > TASK_DESCRIPTION_MAX_LENGTH:
        raise drf_exceptions.ValidationError(
            {
                "description": [
                    f"Description must be at most {TASK_DESCRIPTION_MAX_LENGTH} chars."
                ]
            }
        )
    return raw


def _parse_category_id(raw: Any) -> UUID | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise drf_exceptions.ValidationError(
            {"category_id": ["Category ID must be a UUID string or null."]}
        )
    try:
        return UUID(raw)
    except ValueError as exc:
        raise drf_exceptions.ValidationError(
            {"category_id": ["Category ID must be a valid UUID."]}
        ) from exc


def _parse_level(raw: Any, field: str) -> str | None:
    if raw is None:
        return None
    allowed = TASK_PRIORITY_VALUES if field == "priority" else TASK_EFFORT_VALUES
    if not isinstance(raw, str) or raw not in allowed:
        raise drf_exceptions.ValidationError(
            {field: [f"Must be one of {', '.join(allowed)}, or null."]}
        )
    return raw


def _parse_reminder(raw: Any) -> tuple[TaskReminderInput, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise drf_exceptions.ValidationError(
            {"reminder": ["Reminder must be a JSON object."]}
        )
    mode = raw.get("mode")
    if mode == "off":
        _reject_unknown_fields(raw, frozenset({"mode"}))
        return TaskReminderInput(mode="off"), {"mode": "off"}
    if mode == "custom":
        _reject_unknown_fields(raw, frozenset({"mode", "timing"}))
        timing = raw.get("timing")
        if not isinstance(timing, dict):
            raise drf_exceptions.ValidationError(
                {"reminder.timing": ["Timing must be a JSON object."]}
            )
        tkind = timing.get("kind")
        if tkind == "timed":
            _reject_unknown_fields(timing, frozenset({"kind", "offset_minutes"}))
            offset = timing.get("offset_minutes")
            if (
                isinstance(offset, bool)
                or not isinstance(offset, int)
                or offset not in TIMED_REMINDER_OFFSET_MINUTES
            ):
                raise drf_exceptions.ValidationError(
                    {
                        "reminder.timing.offset_minutes": [
                            "Must be one of 0, 5, 15, 30, 60, or 1440."
                        ]
                    }
                )
            return (
                TaskReminderInput(
                    mode="custom", timing_kind="timed", offset_minutes=offset
                ),
                {
                    "mode": "custom",
                    "timing": {"kind": "timed", "offset_minutes": offset},
                },
            )
        if tkind == "all_day":
            _reject_unknown_fields(timing, frozenset({"kind", "local_time"}))
            lt_raw = timing.get("local_time")
            if not isinstance(lt_raw, str) or not _LOCAL_TIME_RE.match(lt_raw):
                raise drf_exceptions.ValidationError(
                    {
                        "reminder.timing.local_time": [
                            "Use HH:MM 24-hour minute precision."
                        ]
                    }
                )
            hh, mm = lt_raw.split(":")
            return (
                TaskReminderInput(
                    mode="custom",
                    timing_kind="all_day",
                    local_time=time(int(hh), int(mm)),
                ),
                {"mode": "custom", "timing": {"kind": "all_day", "local_time": lt_raw}},
            )
        raise drf_exceptions.ValidationError(
            {"reminder.timing.kind": ["Must be 'timed' or 'all_day'."]}
        )
    raise drf_exceptions.ValidationError(
        {"reminder.mode": ["Must be 'off' or 'custom'."]}
    )


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOCAL_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

_ALLOWED_PREVIEW_FIELDS = frozenset({"pattern", "rule"})
_ALLOWED_SERIES_CREATE_FIELDS = frozenset(
    {
        "title",
        "description",
        "category_id",
        "priority",
        "effort",
        "pattern",
        "rule",
        "reminder",
    }
)
_ALLOWED_CONVERT_FIELDS = frozenset({"pattern", "rule", "changes"})
_ALLOWED_CONVERT_CHANGE_FIELDS = frozenset(
    {"title", "description", "category_id", "priority", "effort", "reminder"}
)


def _parse_iso_date(raw: Any, field: str) -> date:
    if not isinstance(raw, str) or not _ISO_DATE_RE.match(raw):
        raise drf_exceptions.ValidationError(
            {field: ["Enter a valid YYYY-MM-DD calendar date."]}
        )
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise drf_exceptions.ValidationError(
            {field: ["Enter a valid YYYY-MM-DD calendar date."]}
        ) from exc


def _parse_pattern(raw: Any) -> tuple[PatternInput, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise drf_exceptions.ValidationError(
            {"pattern": ["Pattern must be a JSON object."]}
        )
    kind = raw.get("kind")
    if kind == "all_day":
        _reject_unknown_fields(raw, frozenset({"kind", "anchor_date"}))
        if "anchor_date" not in raw:
            raise drf_exceptions.ValidationError(
                {"pattern.anchor_date": ["This field is required."]}
            )
        anchor = _parse_iso_date(raw["anchor_date"], "pattern.anchor_date")
        return (
            PatternInput(kind="all_day", anchor_date=anchor),
            {"kind": "all_day", "anchor_date": anchor.isoformat()},
        )

    if kind == "timed":
        _reject_unknown_fields(
            raw,
            frozenset(
                {
                    "kind",
                    "anchor_date",
                    "local_start_time",
                    "duration_minutes",
                    "origin_timezone",
                }
            ),
        )
        for req in (
            "anchor_date",
            "local_start_time",
            "duration_minutes",
            "origin_timezone",
        ):
            if req not in raw:
                raise drf_exceptions.ValidationError(
                    {f"pattern.{req}": ["This field is required."]}
                )
        anchor = _parse_iso_date(raw["anchor_date"], "pattern.anchor_date")
        raw_time = raw["local_start_time"]
        if not isinstance(raw_time, str) or not _LOCAL_TIME_RE.match(raw_time):
            raise drf_exceptions.ValidationError(
                {"pattern.local_start_time": ["Use HH:MM 24-hour minute precision."]}
            )
        hh, mm = raw_time.split(":")
        local_time = time(int(hh), int(mm))

        raw_dur = raw["duration_minutes"]
        if isinstance(raw_dur, bool) or not isinstance(raw_dur, int):
            raise drf_exceptions.ValidationError(
                {"pattern.duration_minutes": ["Duration must be an integer."]}
            )
        if not (1 <= raw_dur <= 1439):
            raise drf_exceptions.ValidationError(
                {
                    "pattern.duration_minutes": [
                        "Duration must be between 1 and 1439 minutes."
                    ]
                }
            )

        raw_tz = raw["origin_timezone"]
        if not isinstance(raw_tz, str) or not raw_tz.strip() or len(raw_tz) > 100:
            raise drf_exceptions.ValidationError(
                {"pattern.origin_timezone": ["Enter a valid IANA timezone."]}
            )
        tz_clean = raw_tz.strip()
        return (
            PatternInput(
                kind="timed",
                anchor_date=anchor,
                local_start_time=local_time,
                duration_minutes=raw_dur,
                origin_timezone=tz_clean,
            ),
            {
                "kind": "timed",
                "anchor_date": anchor.isoformat(),
                "local_start_time": raw_time,
                "duration_minutes": raw_dur,
                "origin_timezone": tz_clean,
            },
        )

    raise drf_exceptions.ValidationError(
        {"pattern.kind": ["Must be 'timed' or 'all_day'."]}
    )


def _parse_rule(raw: Any) -> tuple[RuleInput, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise drf_exceptions.ValidationError({"rule": ["Rule must be a JSON object."]})
    _reject_unknown_fields(raw, frozenset({"frequency", "interval", "weekdays", "end"}))

    freq = raw.get("frequency")
    if freq not in ("daily", "weekly", "monthly", "yearly"):
        raise drf_exceptions.ValidationError(
            {"rule.frequency": ["Must be daily, weekly, monthly, or yearly."]}
        )

    interval = raw.get("interval")
    if isinstance(interval, bool) or not isinstance(interval, int):
        raise drf_exceptions.ValidationError(
            {"rule.interval": ["Interval must be an integer between 1 and 99."]}
        )
    if not (1 <= interval <= 99):
        raise drf_exceptions.ValidationError(
            {"rule.interval": ["Interval must be between 1 and 99."]}
        )

    weekdays_tuple: tuple[int, ...] | None = None
    if freq == "weekly":
        if "weekdays" not in raw:
            raise drf_exceptions.ValidationError(
                {"rule.weekdays": ["Weekdays are required for weekly recurrence."]}
            )
        raw_days = raw["weekdays"]
        if not isinstance(raw_days, list) or not (1 <= len(raw_days) <= 7):
            raise drf_exceptions.ValidationError(
                {"rule.weekdays": ["Provide 1 to 7 unique ISO weekdays (1..7)."]}
            )
        seen: set[int] = set()
        for item in raw_days:
            if (
                isinstance(item, bool)
                or not isinstance(item, int)
                or not (1 <= item <= 7)
            ):
                raise drf_exceptions.ValidationError(
                    {"rule.weekdays": ["Weekdays must be ISO integers 1..7."]}
                )
            if item in seen:
                raise drf_exceptions.ValidationError(
                    {"rule.weekdays": ["Weekdays must be unique."]}
                )
            seen.add(item)
        weekdays_tuple = tuple(sorted(seen))
    elif "weekdays" in raw:
        raise drf_exceptions.ValidationError(
            {"rule.weekdays": ["Weekdays are only allowed for weekly recurrence."]}
        )

    raw_end = raw.get("end")
    if not isinstance(raw_end, dict):
        raise drf_exceptions.ValidationError(
            {"rule.end": ["End condition must be a JSON object."]}
        )
    end_kind = raw_end.get("kind")
    end_date: date | None = None
    end_count: int | None = None
    if end_kind == "never":
        _reject_unknown_fields(raw_end, frozenset({"kind"}))
        end_fp: dict[str, Any] = {"kind": "never"}
    elif end_kind == "date":
        _reject_unknown_fields(raw_end, frozenset({"kind", "date"}))
        if "date" not in raw_end:
            raise drf_exceptions.ValidationError(
                {"rule.end.date": ["End date is required."]}
            )
        end_date = _parse_iso_date(raw_end["date"], "rule.end.date")
        end_fp = {"kind": "date", "date": end_date.isoformat()}
    elif end_kind == "count":
        _reject_unknown_fields(raw_end, frozenset({"kind", "count"}))
        raw_count = raw_end.get("count")
        if isinstance(raw_count, bool) or not isinstance(raw_count, int):
            raise drf_exceptions.ValidationError(
                {"rule.end.count": ["Count must be an integer between 1 and 999."]}
            )
        if not (1 <= raw_count <= 999):
            raise drf_exceptions.ValidationError(
                {"rule.end.count": ["Count must be between 1 and 999."]}
            )
        end_count = raw_count
        end_fp = {"kind": "count", "count": end_count}
    else:
        raise drf_exceptions.ValidationError(
            {"rule.end.kind": ["Must be 'never', 'date', or 'count'."]}
        )

    rule_fp: dict[str, Any] = {
        "frequency": freq,
        "interval": interval,
        "end": end_fp,
    }
    if weekdays_tuple is not None:
        rule_fp["weekdays"] = list(weekdays_tuple)

    return (
        RuleInput(
            frequency=freq,
            interval=interval,
            weekdays=weekdays_tuple,
            end_type=end_kind,
            end_date=end_date,
            end_count=end_count,
        ),
        rule_fp,
    )


@dataclass(frozen=True, slots=True)
class ValidatedPreviewPayload:
    pattern: PatternInput
    rule: RuleInput


@dataclass(frozen=True, slots=True)
class ValidatedSeriesCreatePayload:
    title: str
    description: str | None
    category_id: UUID | None
    priority: str | None
    effort: str | None
    pattern: PatternInput
    rule: RuleInput
    reminder: TaskReminderInput
    fingerprint_payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ValidatedConvertPayload:
    pattern: PatternInput
    rule: RuleInput
    changes: dict[str, Any]
    fingerprint_payload: dict[str, Any]


def validate_preview_series_payload(data: Any) -> ValidatedPreviewPayload:
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body must be a JSON object."]}
        )
    _reject_unknown_fields(data, _ALLOWED_PREVIEW_FIELDS)
    if "pattern" not in data:
        raise drf_exceptions.ValidationError({"pattern": ["This field is required."]})
    if "rule" not in data:
        raise drf_exceptions.ValidationError({"rule": ["This field is required."]})

    pattern, _ = _parse_pattern(data["pattern"])
    rule, _ = _parse_rule(data["rule"])
    return ValidatedPreviewPayload(pattern=pattern, rule=rule)


def validate_series_create_payload(data: Any) -> ValidatedSeriesCreatePayload:
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body must be a JSON object."]}
        )
    _reject_unknown_fields(data, _ALLOWED_SERIES_CREATE_FIELDS)
    for req in ("title", "pattern", "rule", "reminder"):
        if req not in data:
            raise drf_exceptions.ValidationError({req: ["This field is required."]})

    title = _parse_title(data["title"])
    description = (
        _parse_description(data["description"]) if "description" in data else None
    )
    category_id = (
        _parse_category_id(data["category_id"]) if "category_id" in data else None
    )
    priority = (
        _parse_level(data["priority"], "priority") if "priority" in data else None
    )
    effort = _parse_level(data["effort"], "effort") if "effort" in data else None
    pattern, pattern_fp = _parse_pattern(data["pattern"])
    rule, rule_fp = _parse_rule(data["rule"])
    reminder, reminder_fp = _parse_reminder(data["reminder"])

    fp = {
        "title": title,
        "description": description,
        "category_id": str(category_id) if category_id else None,
        "priority": priority,
        "effort": effort,
        "pattern": pattern_fp,
        "rule": rule_fp,
        "reminder": reminder_fp,
    }
    return ValidatedSeriesCreatePayload(
        title=title,
        description=description,
        category_id=category_id,
        priority=priority,
        effort=effort,
        pattern=pattern,
        rule=rule,
        reminder=reminder,
        fingerprint_payload=fp,
    )


def validate_convert_to_series_payload(data: Any) -> ValidatedConvertPayload:
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body must be a JSON object."]}
        )
    _reject_unknown_fields(data, _ALLOWED_CONVERT_FIELDS)
    if "pattern" not in data:
        raise drf_exceptions.ValidationError({"pattern": ["This field is required."]})
    if "rule" not in data:
        raise drf_exceptions.ValidationError({"rule": ["This field is required."]})

    pattern, pattern_fp = _parse_pattern(data["pattern"])
    rule, rule_fp = _parse_rule(data["rule"])

    changes: dict[str, Any] = {}
    changes_fp: dict[str, Any] = {}
    if "changes" in data:
        raw_changes = data["changes"]
        if not isinstance(raw_changes, dict):
            raise drf_exceptions.ValidationError(
                {"changes": ["Changes must be a JSON object."]}
            )
        _reject_unknown_fields(raw_changes, _ALLOWED_CONVERT_CHANGE_FIELDS)
        if "title" in raw_changes:
            t = _parse_title(raw_changes["title"])
            changes["title"] = t
            changes_fp["title"] = t
        if "description" in raw_changes:
            d = _parse_description(raw_changes["description"])
            changes["description"] = d
            changes_fp["description"] = d
        if "category_id" in raw_changes:
            cid = _parse_category_id(raw_changes["category_id"])
            changes["category_id"] = cid
            changes_fp["category_id"] = str(cid) if cid else None
        if "priority" in raw_changes:
            p = _parse_level(raw_changes["priority"], "priority")
            changes["priority"] = p
            changes_fp["priority"] = p
        if "effort" in raw_changes:
            e = _parse_level(raw_changes["effort"], "effort")
            changes["effort"] = e
            changes_fp["effort"] = e
        if "reminder" in raw_changes:
            rem, rem_fp = _parse_reminder(raw_changes["reminder"])
            changes["reminder"] = rem
            changes_fp["reminder"] = rem_fp

    fp = {
        "pattern": pattern_fp,
        "rule": rule_fp,
        "changes": changes_fp,
    }
    return ValidatedConvertPayload(
        pattern=pattern,
        rule=rule,
        changes=changes,
        fingerprint_payload=fp,
    )
