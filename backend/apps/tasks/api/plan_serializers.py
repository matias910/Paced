"""Strict OpenAPI validators for R05-R07 edit-options, plan, and confirm endpoints."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from rest_framework import exceptions as drf_exceptions

from apps.reminders.models import TIMED_REMINDER_OFFSET_MINUTES
from apps.tasks.api.recurrence_serializers import (
    _parse_category_id,
    _parse_description,
    _parse_iso_date,
    _parse_level,
    _parse_title,
    _reject_unknown_fields,
)

_LOCAL_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

_ALLOWED_OCCURRENCE_CHANGE_FIELDS = frozenset(
    {
        "title",
        "description",
        "category_id",
        "priority",
        "effort",
        "schedule",
        "pattern_patch",
        "rule_patch",
        "reminder",
    }
)
_ALLOWED_PATTERN_PATCH_FIELDS = frozenset(
    {"kind", "anchor_date", "local_start_time", "duration_minutes", "origin_timezone"}
)
_ALLOWED_RULE_PATCH_FIELDS = frozenset({"frequency", "interval", "weekdays", "end"})
_ALLOWED_SCOPES = frozenset({"this", "following", "all"})


def _parse_scheduled_write(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise drf_exceptions.ValidationError(
            {"changes.schedule": ["Schedule must be a JSON object."]}
        )
    kind = raw.get("kind")
    if kind == "all_day":
        _reject_unknown_fields(raw, frozenset({"kind", "date"}))
        if "date" not in raw:
            raise drf_exceptions.ValidationError(
                {"changes.schedule.date": ["This field is required."]}
            )
        d = _parse_iso_date(raw["date"], "changes.schedule.date")
        return {"kind": "all_day", "date": d.isoformat()}
    if kind == "timed":
        _reject_unknown_fields(raw, frozenset({"kind", "start_at", "due_at"}))
        for req in ("start_at", "due_at"):
            if req not in raw or not isinstance(raw[req], str):
                raise drf_exceptions.ValidationError(
                    {f"changes.schedule.{req}": ["Valid ISO-8601 timestamp required."]}
                )
        try:
            s_text = raw["start_at"].strip().replace("Z", "+00:00")
            e_text = raw["due_at"].strip().replace("Z", "+00:00")
            s_dt = datetime.fromisoformat(s_text)
            e_dt = datetime.fromisoformat(e_text)
        except ValueError as exc:
            raise drf_exceptions.ValidationError(
                {"changes.schedule": ["Invalid ISO-8601 timestamp."]}
            ) from exc
        if s_dt.tzinfo is None or e_dt.tzinfo is None:
            raise drf_exceptions.ValidationError(
                {"changes.schedule": ["Timestamps must include timezone offset or Z."]}
            )
        s_utc = s_dt.astimezone(timezone.utc)
        e_utc = e_dt.astimezone(timezone.utc)
        diff = (e_utc - s_utc).total_seconds()
        if diff <= 0 or diff > (23 * 60 + 59) * 60:
            raise drf_exceptions.ValidationError(
                {
                    "changes.schedule": [
                        "due_at must be after start_at and within 23h 59m."
                    ]
                }
            )
        return {
            "kind": "timed",
            "start_at": s_utc.isoformat().replace("+00:00", "Z"),
            "due_at": e_utc.isoformat().replace("+00:00", "Z"),
        }
    raise drf_exceptions.ValidationError(
        {"changes.schedule.kind": ["Must be 'timed' or 'all_day'."]}
    )


def _parse_pattern_patch(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not raw:
        raise drf_exceptions.ValidationError(
            {"changes.pattern_patch": ["Must be a non-empty JSON object."]}
        )
    _reject_unknown_fields(raw, _ALLOWED_PATTERN_PATCH_FIELDS)
    out: dict[str, Any] = {}
    if "kind" in raw:
        if raw["kind"] not in ("timed", "all_day"):
            raise drf_exceptions.ValidationError(
                {"changes.pattern_patch.kind": ["Must be 'timed' or 'all_day'."]}
            )
        out["kind"] = raw["kind"]
    if "anchor_date" in raw:
        d = _parse_iso_date(raw["anchor_date"], "changes.pattern_patch.anchor_date")
        out["anchor_date"] = d.isoformat()
    if "local_start_time" in raw:
        lt = raw["local_start_time"]
        if not isinstance(lt, str) or not _LOCAL_TIME_RE.match(lt):
            raise drf_exceptions.ValidationError(
                {"changes.pattern_patch.local_start_time": ["Use HH:MM format."]}
            )
        out["local_start_time"] = lt
    if "duration_minutes" in raw:
        dur = raw["duration_minutes"]
        if isinstance(dur, bool) or not isinstance(dur, int) or not (1 <= dur <= 1439):
            raise drf_exceptions.ValidationError(
                {
                    "changes.pattern_patch.duration_minutes": [
                        "Duration must be 1..1439."
                    ]
                }
            )
        out["duration_minutes"] = dur
    if "origin_timezone" in raw:
        tz = raw["origin_timezone"]
        if not isinstance(tz, str) or not tz.strip() or len(tz) > 100:
            raise drf_exceptions.ValidationError(
                {"changes.pattern_patch.origin_timezone": ["Valid IANA timezone."]}
            )
        out["origin_timezone"] = tz.strip()
    return out


def _parse_rule_patch(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not raw:
        raise drf_exceptions.ValidationError(
            {"changes.rule_patch": ["Must be a non-empty JSON object."]}
        )
    _reject_unknown_fields(raw, _ALLOWED_RULE_PATCH_FIELDS)
    out: dict[str, Any] = {}
    if "frequency" in raw:
        if raw["frequency"] not in ("daily", "weekly", "monthly", "yearly"):
            raise drf_exceptions.ValidationError(
                {
                    "changes.rule_patch.frequency": [
                        "Must be daily, weekly, monthly, or yearly."
                    ]
                }
            )
        out["frequency"] = raw["frequency"]
    if "interval" in raw:
        iv = raw["interval"]
        if isinstance(iv, bool) or not isinstance(iv, int) or not (1 <= iv <= 99):
            raise drf_exceptions.ValidationError(
                {"changes.rule_patch.interval": ["Interval must be 1..99."]}
            )
        out["interval"] = iv
    if "weekdays" in raw:
        wds = raw["weekdays"]
        if not isinstance(wds, list) or not (1 <= len(wds) <= 7):
            raise drf_exceptions.ValidationError(
                {"changes.rule_patch.weekdays": ["Provide 1..7 unique ISO weekdays."]}
            )
        seen: set[int] = set()
        for item in wds:
            if (
                isinstance(item, bool)
                or not isinstance(item, int)
                or not (1 <= item <= 7)
                or item in seen
            ):
                raise drf_exceptions.ValidationError(
                    {"changes.rule_patch.weekdays": ["Unique ISO weekdays 1..7 only."]}
                )
            seen.add(item)
        out["weekdays"] = sorted(seen)
    if "end" in raw:
        end_obj = raw["end"]
        if not isinstance(end_obj, dict):
            raise drf_exceptions.ValidationError(
                {"changes.rule_patch.end": ["End must be a JSON object."]}
            )
        ek = end_obj.get("kind")
        if ek == "never":
            _reject_unknown_fields(end_obj, frozenset({"kind"}))
            out["end"] = {"kind": "never"}
        elif ek == "date":
            _reject_unknown_fields(end_obj, frozenset({"kind", "date"}))
            if "date" not in end_obj:
                raise drf_exceptions.ValidationError(
                    {"changes.rule_patch.end.date": ["End date is required."]}
                )
            ed = _parse_iso_date(end_obj["date"], "changes.rule_patch.end.date")
            out["end"] = {"kind": "date", "date": ed.isoformat()}
        elif ek == "count":
            _reject_unknown_fields(end_obj, frozenset({"kind", "count"}))
            cnt = end_obj.get("count")
            if (
                isinstance(cnt, bool)
                or not isinstance(cnt, int)
                or not (1 <= cnt <= 999)
            ):
                raise drf_exceptions.ValidationError(
                    {"changes.rule_patch.end.count": ["Count must be 1..999."]}
                )
            out["end"] = {"kind": "count", "count": cnt}
        else:
            raise drf_exceptions.ValidationError(
                {"changes.rule_patch.end.kind": ["Must be never, date, or count."]}
            )
    return out


def _parse_occurrence_reminder(
    raw: Any, *, allow_inherit: bool = True
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise drf_exceptions.ValidationError(
            {"changes.reminder": ["Reminder must be a JSON object."]}
        )
    mode = raw.get("mode")
    if mode == "off":
        _reject_unknown_fields(raw, frozenset({"mode"}))
        return {"mode": "off"}
    if mode == "inherit" and allow_inherit:
        _reject_unknown_fields(raw, frozenset({"mode"}))
        return {"mode": "inherit"}
    if mode == "custom":
        _reject_unknown_fields(raw, frozenset({"mode", "timing"}))
        timing = raw.get("timing")
        if not isinstance(timing, dict):
            raise drf_exceptions.ValidationError(
                {"changes.reminder.timing": ["Timing must be a JSON object."]}
            )
        tk = timing.get("kind")
        if tk == "timed":
            _reject_unknown_fields(timing, frozenset({"kind", "offset_minutes"}))
            off = timing.get("offset_minutes")
            if (
                isinstance(off, bool)
                or not isinstance(off, int)
                or off not in TIMED_REMINDER_OFFSET_MINUTES
            ):
                raise drf_exceptions.ValidationError(
                    {"changes.reminder.timing.offset_minutes": ["Invalid preset."]}
                )
            return {
                "mode": "custom",
                "timing": {"kind": "timed", "offset_minutes": off},
            }
        if tk == "all_day":
            _reject_unknown_fields(timing, frozenset({"kind", "local_time"}))
            lt = timing.get("local_time")
            if not isinstance(lt, str) or not _LOCAL_TIME_RE.match(lt):
                raise drf_exceptions.ValidationError(
                    {"changes.reminder.timing.local_time": ["Use HH:MM format."]}
                )
            return {
                "mode": "custom",
                "timing": {"kind": "all_day", "local_time": lt},
            }
        raise drf_exceptions.ValidationError(
            {"changes.reminder.timing.kind": ["Must be timed or all_day."]}
        )
    raise drf_exceptions.ValidationError(
        {"changes.reminder.mode": ["Invalid reminder mode."]}
    )


def _parse_changes(
    raw: Any,
    *,
    allowed_fields: frozenset[str],
    require_non_empty: bool,
    allow_inherit_reminder: bool = True,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise drf_exceptions.ValidationError(
            {"changes": ["Changes must be a JSON object."]}
        )
    _reject_unknown_fields(raw, allowed_fields)
    if require_non_empty and not raw:
        raise drf_exceptions.ValidationError(
            {"changes": ["Provide at least one changed field."]}
        )
    out: dict[str, Any] = {}
    if "title" in raw:
        out["title"] = _parse_title(raw["title"])
    if "description" in raw:
        out["description"] = _parse_description(raw["description"])
    if "category_id" in raw:
        cid = _parse_category_id(raw["category_id"])
        out["category_id"] = str(cid) if cid is not None else None
    if "priority" in raw:
        out["priority"] = _parse_level(raw["priority"], "priority")
    if "effort" in raw:
        out["effort"] = _parse_level(raw["effort"], "effort")
    if "schedule" in raw:
        out["schedule"] = _parse_scheduled_write(raw["schedule"])
    if "pattern_patch" in raw:
        out["pattern_patch"] = _parse_pattern_patch(raw["pattern_patch"])
    if "rule_patch" in raw:
        out["rule_patch"] = _parse_rule_patch(raw["rule_patch"])
    if "reminder" in raw:
        out["reminder"] = _parse_occurrence_reminder(
            raw["reminder"], allow_inherit=allow_inherit_reminder
        )
    return out


@dataclass(frozen=True, slots=True)
class ValidatedPlanRequest:
    operation: str
    scope: str
    changes: dict[str, Any]
    normalized_request: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ValidatedConfirmPlan:
    confirmation_token: str


def validate_edit_options_payload(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body must be a JSON object."]}
        )
    _reject_unknown_fields(data, frozenset({"changes"}))
    if "changes" not in data:
        raise drf_exceptions.ValidationError({"changes": ["This field is required."]})
    return _parse_changes(
        data["changes"],
        allowed_fields=_ALLOWED_OCCURRENCE_CHANGE_FIELDS,
        require_non_empty=True,
    )


def validate_plan_request_payload(data: Any) -> ValidatedPlanRequest:
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body must be a JSON object."]}
        )
    op = data.get("operation")
    if op == "edit":
        _reject_unknown_fields(data, frozenset({"operation", "scope", "changes"}))
        scope = data.get("scope")
        if scope not in _ALLOWED_SCOPES:
            raise drf_exceptions.ValidationError(
                {"scope": ["Must be 'this', 'following', or 'all'."]}
            )
        if "changes" not in data:
            raise drf_exceptions.ValidationError(
                {"changes": ["This field is required."]}
            )
        changes = _parse_changes(
            data["changes"],
            allowed_fields=_ALLOWED_OCCURRENCE_CHANGE_FIELDS,
            require_non_empty=True,
        )
        return ValidatedPlanRequest(
            operation="edit",
            scope=scope,
            changes=changes,
            normalized_request={
                "operation": "edit",
                "scope": scope,
                "changes": changes,
            },
        )
    if op == "delete":
        _reject_unknown_fields(data, frozenset({"operation", "scope"}))
        scope = data.get("scope")
        if scope not in _ALLOWED_SCOPES:
            raise drf_exceptions.ValidationError(
                {"scope": ["Must be 'this', 'following', or 'all'."]}
            )
        return ValidatedPlanRequest(
            operation="delete",
            scope=scope,
            changes={},
            normalized_request={"operation": "delete", "scope": scope},
        )
    if op == "stop_repeating":
        _reject_unknown_fields(data, frozenset({"operation", "changes"}))
        changes = (
            _parse_changes(
                data["changes"],
                allowed_fields=frozenset(
                    {
                        "title",
                        "description",
                        "category_id",
                        "priority",
                        "effort",
                        "schedule",
                        "reminder",
                    }
                ),
                require_non_empty=False,
                allow_inherit_reminder=False,
            )
            if "changes" in data
            else {}
        )
        return ValidatedPlanRequest(
            operation="stop_repeating",
            scope="following",
            changes=changes,
            normalized_request={"operation": "stop_repeating", "changes": changes},
        )
    if op == "detach":
        _reject_unknown_fields(data, frozenset({"operation", "changes"}))
        changes = (
            _parse_changes(
                data["changes"],
                allowed_fields=frozenset(
                    {"title", "description", "category_id", "priority", "effort"}
                ),
                require_non_empty=False,
            )
            if "changes" in data
            else {}
        )
        return ValidatedPlanRequest(
            operation="detach",
            scope="this",
            changes=changes,
            normalized_request={"operation": "detach", "changes": changes},
        )
    raise drf_exceptions.ValidationError(
        {"operation": ["Must be 'edit', 'delete', 'stop_repeating', or 'detach'."]}
    )


def validate_confirm_plan_payload(data: Any) -> ValidatedConfirmPlan:
    if not isinstance(data, dict):
        raise drf_exceptions.ValidationError(
            {"non_field_errors": ["Request body must be a JSON object."]}
        )
    _reject_unknown_fields(data, frozenset({"confirmation_token", "confirmed"}))
    token = data.get("confirmation_token")
    if not isinstance(token, str) or not token.strip():
        raise drf_exceptions.ValidationError(
            {"confirmation_token": ["A valid confirmation_token is required."]}
        )
    if data.get("confirmed") is not True:
        raise drf_exceptions.ValidationError(
            {"confirmed": ["Must be true to commit a confirmed plan."]}
        )
    return ValidatedConfirmPlan(confirmation_token=token.strip())
