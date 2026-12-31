"""Authoritative reminder configuration & trigger-time resolution services.

Implements the frozen Phase 06.1 / 06.5 M01 reminder configuration model:
- Dual-XOR owner (`task`, `segment`, `occurrence`) and timing (`offset_minutes`
  or `local_reminder_time`).
- Inheritance hierarchy:
  - Standalone task: `off` (no row) or `custom` (row on `task`).
  - Recurrence segment: `off` (no row) or `custom` (row on `segment`).
  - Occurrence: `inherit` (inherits segment default if compatible with effective
    schedule kind), `off` (explicit suppression), or `custom` (row on
    `occurrence_states`).
- Timed triggers: strictly `start_at - timedelta(minutes=offset_minutes)` in UTC.
- All-day triggers: floating `all_day_date` + `local_reminder_time` resolved in
  an explicit IANA timezone with approved DST semantics:
  - Spring-forward gap -> first valid instant after transition.
  - Fall-back fold -> earlier occurrence (`fold=0`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apps.reminders.models import TIMED_REMINDER_OFFSET_MINUTES, Reminder

DEFAULT_TIMED_REMINDER_OFFSET_MINUTES = 30
SUGGESTED_ALL_DAY_REMINDER_TIME = time(9, 0)


class ReminderConfigurationError(Exception):
    """Raised when a reminder configuration or timezone resolution is invalid."""


@dataclass(frozen=True, slots=True)
class EffectiveReminderConfig:
    """Authoritative resolved reminder configuration for a task or occurrence."""

    mode: str  # "off" | "inherit" | "custom"
    timing_kind: str | None  # "timed" | "all_day" | None
    offset_minutes: int | None = None
    local_time: time | None = None

    @property
    def is_enabled(self) -> bool:
        return self.timing_kind is not None

    def to_wire(self) -> dict[str, Any]:
        if self.timing_kind is None:
            return {"mode": self.mode, "effective_timing": None}
        if self.timing_kind == "timed":
            assert self.offset_minutes is not None
            return {
                "mode": self.mode,
                "effective_timing": {
                    "kind": "timed",
                    "offset_minutes": int(self.offset_minutes),
                },
            }
        assert self.local_time is not None
        return {
            "mode": self.mode,
            "effective_timing": {
                "kind": "all_day",
                "local_time": self.local_time.strftime("%H:%M"),
            },
        }


def resolve_effective_reminder_for_task(
    *,
    schedule_kind: str,
    task_reminder: Reminder | None,
) -> EffectiveReminderConfig:
    """Resolve effective reminder configuration for a standalone task."""
    if schedule_kind == "unscheduled" or task_reminder is None:
        return EffectiveReminderConfig(mode="off", timing_kind=None)
    if schedule_kind == "timed" and task_reminder.offset_minutes is not None:
        return EffectiveReminderConfig(
            mode="custom",
            timing_kind="timed",
            offset_minutes=int(task_reminder.offset_minutes),
        )
    if schedule_kind == "all_day" and task_reminder.local_reminder_time is not None:
        return EffectiveReminderConfig(
            mode="custom",
            timing_kind="all_day",
            local_time=task_reminder.local_reminder_time,
        )
    return EffectiveReminderConfig(mode="off", timing_kind=None)


def resolve_effective_reminder_for_occurrence(
    *,
    schedule_kind: str,
    occurrence_reminder_mode: str | None,
    segment_reminder: Reminder | None,
    occurrence_reminder: Reminder | None,
) -> EffectiveReminderConfig:
    """Resolve effective reminder configuration for a recurring occurrence."""
    mode = occurrence_reminder_mode or "inherit"
    if mode == "off":
        return EffectiveReminderConfig(mode="off", timing_kind=None)

    if mode == "custom":
        if occurrence_reminder is None:
            return EffectiveReminderConfig(mode="custom", timing_kind=None)
        if schedule_kind == "timed" and occurrence_reminder.offset_minutes is not None:
            return EffectiveReminderConfig(
                mode="custom",
                timing_kind="timed",
                offset_minutes=int(occurrence_reminder.offset_minutes),
            )
        if (
            schedule_kind == "all_day"
            and occurrence_reminder.local_reminder_time is not None
        ):
            return EffectiveReminderConfig(
                mode="custom",
                timing_kind="all_day",
                local_time=occurrence_reminder.local_reminder_time,
            )
        return EffectiveReminderConfig(mode="custom", timing_kind=None)

    # Default: inherit from live segment default (only if compatible with schedule kind)
    if segment_reminder is None:
        return EffectiveReminderConfig(mode="inherit", timing_kind=None)
    if schedule_kind == "timed" and segment_reminder.offset_minutes is not None:
        return EffectiveReminderConfig(
            mode="inherit",
            timing_kind="timed",
            offset_minutes=int(segment_reminder.offset_minutes),
        )
    if schedule_kind == "all_day" and segment_reminder.local_reminder_time is not None:
        return EffectiveReminderConfig(
            mode="inherit",
            timing_kind="all_day",
            local_time=segment_reminder.local_reminder_time,
        )
    return EffectiveReminderConfig(mode="inherit", timing_kind=None)


def resolve_timed_trigger_utc(
    *,
    start_at: datetime,
    offset_minutes: int,
) -> datetime:
    """Compute authoritative UTC trigger instant for a timed activity.

    Timed offsets are strictly anchored to `start_at` (never `due_at`) and use
    elapsed UTC minutes so DST transitions never distort elapsed lead time.
    """
    if start_at.tzinfo is None:
        raise ReminderConfigurationError("start_at must be timezone-aware UTC.")
    if offset_minutes not in TIMED_REMINDER_OFFSET_MINUTES:
        raise ReminderConfigurationError(
            f"Unsupported timed reminder offset: {offset_minutes}."
        )
    return start_at.astimezone(dt_timezone.utc) - timedelta(minutes=int(offset_minutes))


def resolve_all_day_trigger_utc(
    *,
    floating_date: date,
    local_time: time,
    tz_name: str,
) -> datetime:
    """Resolve an all-day floating date + local wall time to UTC in `tz_name`.

    Approved DST semantics (matching recurrence & PF-03 verification):
    - Fall-back fold: earlier occurrence (`fold=0`).
    - Spring-forward gap (nonexistent local wall time): first valid instant
      after the DST transition.
    """
    if local_time.second != 0 or local_time.microsecond != 0:
        raise ReminderConfigurationError(
            "All-day reminder local time must have minute precision."
        )
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ReminderConfigurationError(
            f"Invalid IANA timezone: {tz_name!r}."
        ) from exc

    naive = datetime.combine(floating_date, local_time)
    cand_0 = naive.replace(tzinfo=tz, fold=0)
    cand_1 = naive.replace(tzinfo=tz, fold=1)

    utc_0 = cand_0.astimezone(dt_timezone.utc)
    utc_1 = cand_1.astimezone(dt_timezone.utc)

    # Check if `naive` round-trips cleanly in `tz` (normal or fall-back fold).
    rt_0 = utc_0.astimezone(tz)
    if rt_0.replace(tzinfo=None) == naive:
        # Normal time or fall-back fold: always pick the earlier occurrence (fold=0).
        return utc_0

    rt_1 = utc_1.astimezone(tz)
    if rt_1.replace(tzinfo=None) == naive:
        return utc_1

    # Spring-forward gap: find the exact first valid instant after the transition
    # by binary-searching between (utc_1 - 1s) and utc_0 (where offset jumped).
    lo = min(utc_0, utc_1) - timedelta(hours=2)
    hi = max(utc_0, utc_1) + timedelta(hours=2)
    lo_s = int(lo.timestamp())
    hi_s = int(hi.timestamp())
    while lo_s < hi_s:
        mid_s = (lo_s + hi_s) // 2
        mid_local = datetime.fromtimestamp(mid_s, tz=dt_timezone.utc).astimezone(tz)
        if mid_local.replace(tzinfo=None) < naive:
            lo_s = mid_s + 1
        else:
            hi_s = mid_s
    return datetime.fromtimestamp(lo_s, tz=dt_timezone.utc)
