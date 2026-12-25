from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import StrEnum
from typing import Final
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from verification.recurrence.scoped_deletion_oracle import (
    LifecycleDisposition,
    SlotStatus,
)
from verification.recurrence.segment_oracle import OccurrenceCoordinate

VALID_TIMED_REMINDER_OFFSETS: Final[frozenset[int]] = frozenset(
    {0, 5, 15, 30, 60, 1440}
)
MAX_TIMED_DURATION_MINUTES: Final[int] = 23 * 60 + 59


class _UnsetType:
    """Sentinel distinguishing an omitted update from an explicit None."""

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Final = _UnsetType()


class ScheduleKind(StrEnum):
    ALL_DAY = "all_day"
    TIMED = "timed"


class PriorityLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class EffortLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class OverrideField(StrEnum):
    TITLE = "title"
    DESCRIPTION = "description"
    CATEGORY = "category"
    PRIORITY = "priority"
    EFFORT = "effort"
    SCHEDULE = "schedule"


class ValueOrigin(StrEnum):
    INHERITED = "inherited"
    OVERRIDE = "override"
    EXPLICIT_CLEAR = "explicit_clear"
    COMPLETION_SNAPSHOT = "completion_snapshot"


class SegmentReminderMode(StrEnum):
    OFF = "off"
    CUSTOM = "custom"


class OccurrenceReminderMode(StrEnum):
    INHERIT = "inherit"
    OFF = "off"
    CUSTOM = "custom"


class ReminderSource(StrEnum):
    INHERITED_CUSTOM = "inherited_custom"
    INHERITED_OFF = "inherited_off"
    EXPLICIT_OFF = "explicit_off"
    EXPLICIT_CUSTOM = "explicit_custom"
    SUPPRESSED = "suppressed"


def _validate_uuid(value: object, name: str) -> UUID:
    if not isinstance(value, UUID):
        raise ValueError(f"{name} must be a UUID.")
    return value


def _validate_non_empty_str(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string.")
    return value


def _validate_calendar_date(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise ValueError(f"{name} must be a calendar date.")
    return value


def _validate_aware_utc_datetime(value: object, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError(f"{name} must be a timezone-aware datetime.")
    return value.astimezone(timezone.utc)


def _validate_non_bool_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    return value


def _validate_iana_timezone(value: object, name: str) -> ZoneInfo:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a valid IANA timezone name.")
    try:
        return ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"{name} must be a valid IANA timezone name.") from exc


@dataclass(frozen=True, slots=True)
class AllDaySchedule:
    day: date

    def __post_init__(self) -> None:
        _validate_calendar_date(self.day, "day")

    @property
    def kind(self) -> ScheduleKind:
        return ScheduleKind.ALL_DAY


@dataclass(frozen=True, slots=True)
class TimedSchedule:
    start_at: datetime
    due_at: datetime

    def __post_init__(self) -> None:
        start_utc = _validate_aware_utc_datetime(self.start_at, "start_at")
        due_utc = _validate_aware_utc_datetime(self.due_at, "due_at")
        if due_utc <= start_utc:
            raise ValueError("due_at must be strictly greater than start_at.")
        if due_utc - start_utc > timedelta(minutes=MAX_TIMED_DURATION_MINUTES):
            raise ValueError("Timed schedule duration cannot exceed 23 hours 59 min.")
        object.__setattr__(self, "start_at", start_utc)
        object.__setattr__(self, "due_at", due_utc)

    @property
    def kind(self) -> ScheduleKind:
        return ScheduleKind.TIMED

    @property
    def duration(self) -> timedelta:
        return self.due_at - self.start_at


OccurrenceSchedule = AllDaySchedule | TimedSchedule


@dataclass(frozen=True, slots=True)
class AllDayScheduleTemplate:
    @property
    def kind(self) -> ScheduleKind:
        return ScheduleKind.ALL_DAY

    def resolve(self, nominal_date: date) -> AllDaySchedule:
        _validate_calendar_date(nominal_date, "nominal_date")
        return AllDaySchedule(day=nominal_date)


@dataclass(frozen=True, slots=True)
class TimedScheduleTemplate:
    local_start_time: time
    duration_minutes: int
    origin_timezone: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.local_start_time, time)
            or self.local_start_time.tzinfo is not None
        ):
            raise ValueError("local_start_time must be a naive time.")
        if self.local_start_time.second != 0 or self.local_start_time.microsecond != 0:
            raise ValueError("local_start_time must have minute precision.")
        duration = _validate_non_bool_int(self.duration_minutes, "duration_minutes")
        if not (1 <= duration <= MAX_TIMED_DURATION_MINUTES):
            raise ValueError("duration_minutes must be between 1 and 1439.")
        _validate_iana_timezone(self.origin_timezone, "origin_timezone")

    @property
    def kind(self) -> ScheduleKind:
        return ScheduleKind.TIMED

    def resolve(self, nominal_date: date) -> TimedSchedule:
        _validate_calendar_date(nominal_date, "nominal_date")
        tz = ZoneInfo(self.origin_timezone)
        naive = datetime.combine(nominal_date, self.local_start_time)

        # Check whether the wall-clock instant is valid in the origin timezone.
        # On a fall-back fold, fold=0 selects the earlier occurrence.
        dt_fold0 = naive.replace(tzinfo=tz, fold=0)
        roundtrip0 = dt_fold0.astimezone(timezone.utc).astimezone(tz)
        if roundtrip0.replace(tzinfo=None) == naive:
            start_utc = dt_fold0.astimezone(timezone.utc)
        else:
            # Spring-forward DST gap: advance to the first valid local instant after
            # the gap.
            probe = naive
            while True:
                probe += timedelta(minutes=1)
                cand = probe.replace(tzinfo=tz, fold=0)
                rt = cand.astimezone(timezone.utc).astimezone(tz)
                if rt.replace(tzinfo=None) == probe:
                    start_utc = cand.astimezone(timezone.utc)
                    break

        due_utc = start_utc + timedelta(minutes=self.duration_minutes)
        return TimedSchedule(start_at=start_utc, due_at=due_utc)


ScheduleTemplate = AllDayScheduleTemplate | TimedScheduleTemplate


@dataclass(frozen=True, slots=True)
class TimedReminderConfig:
    offset_minutes: int

    def __post_init__(self) -> None:
        resolved = _validate_non_bool_int(self.offset_minutes, "offset_minutes")
        if resolved not in VALID_TIMED_REMINDER_OFFSETS:
            raise ValueError("offset_minutes must be one of 0, 5, 15, 30, 60, or 1440.")

    @property
    def schedule_kind(self) -> ScheduleKind:
        return ScheduleKind.TIMED


@dataclass(frozen=True, slots=True)
class AllDayReminderConfig:
    local_time: time

    def __post_init__(self) -> None:
        if not isinstance(self.local_time, time) or self.local_time.tzinfo is not None:
            raise ValueError("local_time must be a naive time.")
        if self.local_time.second != 0 or self.local_time.microsecond != 0:
            raise ValueError("local_time must have minute precision.")

    @property
    def schedule_kind(self) -> ScheduleKind:
        return ScheduleKind.ALL_DAY


ReminderSpec = TimedReminderConfig | AllDayReminderConfig


@dataclass(frozen=True, slots=True)
class SegmentReminderConfig:
    mode: SegmentReminderMode = SegmentReminderMode.OFF
    spec: ReminderSpec | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.mode, str):
            raise ValueError("mode must be 'off' or 'custom'.")
        resolved_mode = SegmentReminderMode(self.mode)
        object.__setattr__(self, "mode", resolved_mode)

        if resolved_mode == SegmentReminderMode.OFF:
            if self.spec is not None:
                raise ValueError("OFF segment reminder cannot carry a spec.")
        else:
            if not isinstance(self.spec, (TimedReminderConfig, AllDayReminderConfig)):
                raise ValueError(
                    "CUSTOM segment reminder requires a TimedReminderConfig or "
                    "AllDayReminderConfig."
                )


@dataclass(frozen=True, slots=True)
class EffectiveSegmentDefaults:
    title: str
    schedule_template: ScheduleTemplate
    description: str | None = None
    category_id: UUID | None = None
    priority: PriorityLevel | None = None
    effort: EffortLevel | None = None
    reminder: SegmentReminderConfig = SegmentReminderConfig(SegmentReminderMode.OFF)

    def __post_init__(self) -> None:
        _validate_non_empty_str(self.title, "title")
        if not isinstance(
            self.schedule_template, (AllDayScheduleTemplate, TimedScheduleTemplate)
        ):
            raise ValueError(
                "schedule_template must be AllDayScheduleTemplate or "
                "TimedScheduleTemplate."
            )
        if self.description is not None and not isinstance(self.description, str):
            raise ValueError("description must be a string or None.")
        if self.category_id is not None:
            _validate_uuid(self.category_id, "category_id")
        if self.priority is not None:
            object.__setattr__(self, "priority", PriorityLevel(self.priority))
        if self.effort is not None:
            object.__setattr__(self, "effort", EffortLevel(self.effort))
        if not isinstance(self.reminder, SegmentReminderConfig):
            raise ValueError("reminder must be a SegmentReminderConfig.")
        if (
            self.reminder.spec is not None
            and self.reminder.spec.schedule_kind != self.schedule_template.kind
        ):
            raise ValueError("Segment reminder spec must match schedule_template kind.")


@dataclass(frozen=True, slots=True, order=True)
class LogicalSlotOrder:
    segment_order: int
    slot_index: int

    def __post_init__(self) -> None:
        seg = _validate_non_bool_int(self.segment_order, "segment_order")
        idx = _validate_non_bool_int(self.slot_index, "slot_index")
        if seg < 0 or idx < 0:
            raise ValueError("segment_order and slot_index must be non-negative.")


@dataclass(frozen=True, slots=True)
class OccurrenceSlotIdentity:
    occurrence_id: UUID
    origin_coordinate: OccurrenceCoordinate
    origin_nominal_date: date
    current_coordinate: OccurrenceCoordinate
    logical_order: LogicalSlotOrder

    def __post_init__(self) -> None:
        _validate_uuid(self.occurrence_id, "occurrence_id")
        if not isinstance(self.origin_coordinate, OccurrenceCoordinate):
            raise ValueError("origin_coordinate must be an OccurrenceCoordinate.")
        _validate_calendar_date(self.origin_nominal_date, "origin_nominal_date")
        if not isinstance(self.current_coordinate, OccurrenceCoordinate):
            raise ValueError("current_coordinate must be an OccurrenceCoordinate.")
        if not isinstance(self.logical_order, LogicalSlotOrder):
            raise ValueError("logical_order must be a LogicalSlotOrder.")


@dataclass(frozen=True, slots=True)
class OccurrenceStateRecord:
    occurrence_id: UUID
    origin_coordinate: OccurrenceCoordinate
    origin_nominal_date: date
    last_coordinate: OccurrenceCoordinate
    disposition: LifecycleDisposition = LifecycleDisposition.ACTIVE
    status: SlotStatus | None = SlotStatus.PENDING
    completed_at: datetime | None = None
    completion_snapshot: OccurrenceSchedule | None = None
    override_mask: frozenset[OverrideField] = frozenset()
    override_title: str | None = None
    override_description: str | None = None
    override_category_id: UUID | None = None
    override_priority: PriorityLevel | None = None
    override_effort: EffortLevel | None = None
    override_schedule: OccurrenceSchedule | None = None
    reminder_mode: OccurrenceReminderMode | None = OccurrenceReminderMode.INHERIT
    custom_reminder: ReminderSpec | None = None

    def __post_init__(self) -> None:
        _validate_uuid(self.occurrence_id, "occurrence_id")
        if not isinstance(self.origin_coordinate, OccurrenceCoordinate):
            raise ValueError("origin_coordinate must be an OccurrenceCoordinate.")
        _validate_calendar_date(self.origin_nominal_date, "origin_nominal_date")
        if not isinstance(self.last_coordinate, OccurrenceCoordinate):
            raise ValueError("last_coordinate must be an OccurrenceCoordinate.")

        resolved_disp = LifecycleDisposition(self.disposition)
        object.__setattr__(self, "disposition", resolved_disp)

        if not isinstance(self.override_mask, frozenset) or not all(
            isinstance(field, OverrideField) for field in self.override_mask
        ):
            raise ValueError("override_mask must be a frozenset of OverrideField.")

        if resolved_disp != LifecycleDisposition.ACTIVE:
            if (
                self.status is not None
                or self.completed_at is not None
                or self.completion_snapshot is not None
                or self.override_mask
                or self.override_title is not None
                or self.override_description is not None
                or self.override_category_id is not None
                or self.override_priority is not None
                or self.override_effort is not None
                or self.override_schedule is not None
                or self.reminder_mode is not None
                or self.custom_reminder is not None
            ):
                raise ValueError(
                    "Non-active suppression tombstones must not retain status, "
                    "completion snapshot, overrides, or reminder configuration."
                )
            return

        if self.status is None:
            raise ValueError("Active occurrence state requires status.")
        resolved_status = SlotStatus(self.status)
        object.__setattr__(self, "status", resolved_status)

        if resolved_status == SlotStatus.PENDING:
            if self.completed_at is not None or self.completion_snapshot is not None:
                raise ValueError(
                    "Pending occurrence cannot carry completed_at or "
                    "completion_snapshot."
                )
        else:
            if self.completed_at is None:
                raise ValueError("Completed occurrence requires completed_at.")
            utc_completed = _validate_aware_utc_datetime(
                self.completed_at, "completed_at"
            )
            object.__setattr__(self, "completed_at", utc_completed)
            if not isinstance(
                self.completion_snapshot, (AllDaySchedule, TimedSchedule)
            ):
                raise ValueError(
                    "Completed occurrence requires an AllDaySchedule or "
                    "TimedSchedule completion_snapshot."
                )

        # Validate override columns against explicit override_mask
        if OverrideField.TITLE in self.override_mask:
            _validate_non_empty_str(self.override_title, "override_title")
        elif self.override_title is not None:
            raise ValueError("override_title must be None when TITLE is not in mask.")

        if OverrideField.DESCRIPTION in self.override_mask:
            if self.override_description is not None and not isinstance(
                self.override_description, str
            ):
                raise ValueError("override_description must be a string or None.")
        elif self.override_description is not None:
            raise ValueError(
                "override_description must be None when DESCRIPTION is not in mask."
            )

        if OverrideField.CATEGORY in self.override_mask:
            if self.override_category_id is not None:
                _validate_uuid(self.override_category_id, "override_category_id")
        elif self.override_category_id is not None:
            raise ValueError(
                "override_category_id must be None when CATEGORY is not in mask."
            )

        if OverrideField.PRIORITY in self.override_mask:
            if self.override_priority is not None:
                object.__setattr__(
                    self, "override_priority", PriorityLevel(self.override_priority)
                )
        elif self.override_priority is not None:
            raise ValueError(
                "override_priority must be None when PRIORITY is not in mask."
            )

        if OverrideField.EFFORT in self.override_mask:
            if self.override_effort is not None:
                object.__setattr__(
                    self, "override_effort", EffortLevel(self.override_effort)
                )
        elif self.override_effort is not None:
            raise ValueError("override_effort must be None when EFFORT is not in mask.")

        if OverrideField.SCHEDULE in self.override_mask:
            if not isinstance(self.override_schedule, (AllDaySchedule, TimedSchedule)):
                raise ValueError(
                    "override_schedule must be an AllDaySchedule or TimedSchedule "
                    "when SCHEDULE is in mask."
                )
        elif self.override_schedule is not None:
            raise ValueError(
                "override_schedule must be None when SCHEDULE is not in mask."
            )

        if self.reminder_mode is None:
            raise ValueError("Active occurrence state requires reminder_mode.")
        resolved_rm = OccurrenceReminderMode(self.reminder_mode)
        object.__setattr__(self, "reminder_mode", resolved_rm)
        if resolved_rm == OccurrenceReminderMode.CUSTOM:
            if not isinstance(
                self.custom_reminder, (TimedReminderConfig, AllDayReminderConfig)
            ):
                raise ValueError(
                    "CUSTOM occurrence reminder requires a valid custom_reminder."
                )
        elif self.custom_reminder is not None:
            raise ValueError(
                "custom_reminder must be None when reminder_mode is not CUSTOM."
            )

    @property
    def is_default_pending_compactable(self) -> bool:
        return (
            self.disposition == LifecycleDisposition.ACTIVE
            and self.status == SlotStatus.PENDING
            and not self.override_mask
            and self.reminder_mode == OccurrenceReminderMode.INHERIT
            and self.custom_reminder is None
        )


@dataclass(frozen=True, slots=True)
class FieldOrigins:
    title: ValueOrigin
    description: ValueOrigin
    category: ValueOrigin
    priority: ValueOrigin
    effort: ValueOrigin
    schedule: ValueOrigin


@dataclass(frozen=True, slots=True)
class ResolvedOccurrence:
    occurrence_id: UUID
    origin_coordinate: OccurrenceCoordinate
    origin_nominal_date: date
    current_coordinate: OccurrenceCoordinate
    logical_order: LogicalSlotOrder
    disposition: LifecycleDisposition
    is_virtual: bool
    status: SlotStatus | None
    completed_at: datetime | None
    title: str | None
    description: str | None
    category_id: UUID | None
    priority: PriorityLevel | None
    effort: EffortLevel | None
    effective_schedule: OccurrenceSchedule | None
    field_origins: FieldOrigins | None
    effective_reminder: ReminderSpec | None
    reminder_source: ReminderSource
    is_reminder_delivery_eligible: bool
    is_overdue: bool = False
    is_currently_active: bool = False


@dataclass(frozen=True, slots=True)
class DetachedTaskSnapshot:
    task_id: UUID
    origin_occurrence_id: UUID
    origin_nominal_date: date
    status: SlotStatus
    completed_at: datetime | None
    title: str
    description: str | None
    category_id: UUID | None
    priority: PriorityLevel | None
    effort: EffortLevel | None
    effective_schedule: OccurrenceSchedule | None
    effective_reminder: ReminderSpec | None

    def __post_init__(self) -> None:
        _validate_uuid(self.task_id, "task_id")
        _validate_uuid(self.origin_occurrence_id, "origin_occurrence_id")
        if self.task_id == self.origin_occurrence_id:
            raise ValueError(
                "Detached task_id must be distinct from origin_occurrence_id."
            )
        _validate_calendar_date(self.origin_nominal_date, "origin_nominal_date")
        resolved_status = SlotStatus(self.status)
        object.__setattr__(self, "status", resolved_status)
        if resolved_status == SlotStatus.COMPLETED:
            if self.completed_at is None:
                raise ValueError("Completed detached task requires completed_at.")
            object.__setattr__(
                self,
                "completed_at",
                _validate_aware_utc_datetime(self.completed_at, "completed_at"),
            )
            if self.effective_reminder is not None:
                raise ValueError(
                    "Completed detached task must not carry an active reminder."
                )
        elif self.completed_at is not None:
            raise ValueError("Pending detached task must not carry completed_at.")
        if self.effective_schedule is None and self.effective_reminder is not None:
            raise ValueError(
                "Unscheduled detached task cannot have an active reminder."
            )
        _validate_non_empty_str(self.title, "title")


@dataclass(frozen=True, slots=True)
class StructuralRemovalOutcome:
    updated_states: Mapping[UUID, OccurrenceStateRecord]
    detached_tasks: tuple[DetachedTaskSnapshot, ...]
    detached_occurrence_ids: tuple[UUID, ...]
    discarded_future_pending_ids: tuple[UUID, ...]


def is_schedule_overdue(
    schedule: OccurrenceSchedule,
    *,
    as_of: datetime,
    display_timezone: str = "UTC",
) -> bool:
    now_utc = _validate_aware_utc_datetime(as_of, "as_of")
    tz = _validate_iana_timezone(display_timezone, "display_timezone")
    if isinstance(schedule, TimedSchedule):
        return now_utc > schedule.due_at
    local_today = now_utc.astimezone(tz).date()
    return local_today > schedule.day


def is_schedule_currently_active(
    schedule: OccurrenceSchedule,
    *,
    as_of: datetime,
    display_timezone: str = "UTC",
) -> bool:
    now_utc = _validate_aware_utc_datetime(as_of, "as_of")
    tz = _validate_iana_timezone(display_timezone, "display_timezone")
    if isinstance(schedule, TimedSchedule):
        return schedule.start_at <= now_utc <= schedule.due_at
    local_today = now_utc.astimezone(tz).date()
    return local_today == schedule.day


def make_suppression_tombstone(
    slot: OccurrenceSlotIdentity,
    disposition: LifecycleDisposition,
) -> OccurrenceStateRecord:
    if disposition == LifecycleDisposition.ACTIVE:
        raise ValueError("Suppression tombstone cannot have ACTIVE disposition.")
    return OccurrenceStateRecord(
        occurrence_id=slot.occurrence_id,
        origin_coordinate=slot.origin_coordinate,
        origin_nominal_date=slot.origin_nominal_date,
        last_coordinate=slot.current_coordinate,
        disposition=disposition,
        status=None,
        completed_at=None,
        completion_snapshot=None,
        override_mask=frozenset(),
        reminder_mode=None,
        custom_reminder=None,
    )


def _resolve_nullable_field(
    field: OverrideField,
    override_value: object,
    default_value: object,
    mask: frozenset[OverrideField],
) -> tuple[object, ValueOrigin]:
    if field not in mask:
        return default_value, ValueOrigin.INHERITED
    if override_value is None:
        return None, ValueOrigin.EXPLICIT_CLEAR
    return override_value, ValueOrigin.OVERRIDE


def resolve_occurrence(
    slot: OccurrenceSlotIdentity,
    defaults: EffectiveSegmentDefaults,
    state: OccurrenceStateRecord | None = None,
    *,
    as_of: datetime | None = None,
    display_timezone: str = "UTC",
) -> ResolvedOccurrence:
    """Resolve effective properties, schedule, status, and reminder without writes."""
    if not isinstance(slot, OccurrenceSlotIdentity):
        raise ValueError("slot must be an OccurrenceSlotIdentity.")
    if not isinstance(defaults, EffectiveSegmentDefaults):
        raise ValueError("defaults must be an EffectiveSegmentDefaults.")
    if state is not None:
        if not isinstance(state, OccurrenceStateRecord):
            raise ValueError("state must be an OccurrenceStateRecord or None.")
        if state.occurrence_id != slot.occurrence_id:
            raise ValueError("state.occurrence_id must match slot.occurrence_id.")
        if state.origin_coordinate != slot.origin_coordinate:
            raise ValueError(
                "state.origin_coordinate must match slot.origin_coordinate."
            )
        if state.origin_nominal_date != slot.origin_nominal_date:
            raise ValueError(
                "state.origin_nominal_date must match slot.origin_nominal_date."
            )

    if state is not None and state.disposition != LifecycleDisposition.ACTIVE:
        return ResolvedOccurrence(
            occurrence_id=slot.occurrence_id,
            origin_coordinate=slot.origin_coordinate,
            origin_nominal_date=slot.origin_nominal_date,
            current_coordinate=slot.current_coordinate,
            logical_order=slot.logical_order,
            disposition=state.disposition,
            is_virtual=False,
            status=None,
            completed_at=None,
            title=None,
            description=None,
            category_id=None,
            priority=None,
            effort=None,
            effective_schedule=None,
            field_origins=None,
            effective_reminder=None,
            reminder_source=ReminderSource.SUPPRESSED,
            is_reminder_delivery_eligible=False,
            is_overdue=False,
            is_currently_active=False,
        )

    is_virtual = state is None
    mask = state.override_mask if state is not None else frozenset()
    status = state.status if state is not None else SlotStatus.PENDING
    assert status is not None
    completed_at = state.completed_at if state is not None else None

    if OverrideField.TITLE in mask:
        assert state is not None and state.override_title is not None
        eff_title = state.override_title
        title_origin = ValueOrigin.OVERRIDE
    else:
        eff_title = defaults.title
        title_origin = ValueOrigin.INHERITED

    eff_desc, desc_origin = _resolve_nullable_field(
        OverrideField.DESCRIPTION,
        state.override_description if state is not None else None,
        defaults.description,
        mask,
    )
    eff_cat, cat_origin = _resolve_nullable_field(
        OverrideField.CATEGORY,
        state.override_category_id if state is not None else None,
        defaults.category_id,
        mask,
    )
    eff_prio, prio_origin = _resolve_nullable_field(
        OverrideField.PRIORITY,
        state.override_priority if state is not None else None,
        defaults.priority,
        mask,
    )
    eff_effort, effort_origin = _resolve_nullable_field(
        OverrideField.EFFORT,
        state.override_effort if state is not None else None,
        defaults.effort,
        mask,
    )

    # Completion snapshot takes precedence for historical scheduling protection.
    if status == SlotStatus.COMPLETED:
        assert state is not None and state.completion_snapshot is not None
        eff_schedule: OccurrenceSchedule = state.completion_snapshot
        schedule_origin = ValueOrigin.COMPLETION_SNAPSHOT
    elif OverrideField.SCHEDULE in mask:
        assert state is not None and state.override_schedule is not None
        eff_schedule = state.override_schedule
        schedule_origin = ValueOrigin.OVERRIDE
    else:
        eff_schedule = defaults.schedule_template.resolve(slot.origin_nominal_date)
        schedule_origin = ValueOrigin.INHERITED

    # Resolve reminder configuration (inherit / off / custom) against effective schedule
    reminder_mode = (
        state.reminder_mode if state is not None else OccurrenceReminderMode.INHERIT
    )
    assert reminder_mode is not None

    if reminder_mode == OccurrenceReminderMode.OFF:
        eff_reminder: ReminderSpec | None = None
        reminder_source = ReminderSource.EXPLICIT_OFF
    elif reminder_mode == OccurrenceReminderMode.CUSTOM:
        assert state is not None and state.custom_reminder is not None
        if state.custom_reminder.schedule_kind != eff_schedule.kind:
            raise ValueError(
                "Custom occurrence reminder is incompatible with effective schedule "
                "mode."
            )
        eff_reminder = state.custom_reminder
        reminder_source = ReminderSource.EXPLICIT_CUSTOM
    else:
        if (
            defaults.reminder.mode == SegmentReminderMode.CUSTOM
            and defaults.reminder.spec is not None
            and defaults.reminder.spec.schedule_kind == eff_schedule.kind
        ):
            eff_reminder = defaults.reminder.spec
            reminder_source = ReminderSource.INHERITED_CUSTOM
        else:
            eff_reminder = None
            reminder_source = ReminderSource.INHERITED_OFF

    is_delivery_eligible = status == SlotStatus.PENDING and eff_reminder is not None

    overdue = False
    currently_active = False
    if as_of is not None and status == SlotStatus.PENDING:
        overdue = is_schedule_overdue(
            eff_schedule, as_of=as_of, display_timezone=display_timezone
        )
        currently_active = is_schedule_currently_active(
            eff_schedule, as_of=as_of, display_timezone=display_timezone
        )

    return ResolvedOccurrence(
        occurrence_id=slot.occurrence_id,
        origin_coordinate=slot.origin_coordinate,
        origin_nominal_date=slot.origin_nominal_date,
        current_coordinate=slot.current_coordinate,
        logical_order=slot.logical_order,
        disposition=LifecycleDisposition.ACTIVE,
        is_virtual=is_virtual,
        status=status,
        completed_at=completed_at,
        title=eff_title,
        description=eff_desc,  # type: ignore[arg-type]
        category_id=eff_cat,  # type: ignore[arg-type]
        priority=eff_prio,  # type: ignore[arg-type]
        effort=eff_effort,  # type: ignore[arg-type]
        effective_schedule=eff_schedule,
        field_origins=FieldOrigins(
            title=title_origin,
            description=desc_origin,
            category=cat_origin,
            priority=prio_origin,
            effort=effort_origin,
            schedule=schedule_origin,
        ),
        effective_reminder=eff_reminder,
        reminder_source=reminder_source,
        is_reminder_delivery_eligible=is_delivery_eligible,
        is_overdue=overdue,
        is_currently_active=currently_active,
    )


def complete_occurrence(
    slot: OccurrenceSlotIdentity,
    defaults: EffectiveSegmentDefaults,
    state: OccurrenceStateRecord | None,
    *,
    completed_at: datetime,
) -> OccurrenceStateRecord:
    utc_completed = _validate_aware_utc_datetime(completed_at, "completed_at")
    resolved = resolve_occurrence(slot, defaults, state)
    if resolved.disposition != LifecycleDisposition.ACTIVE:
        raise ValueError("Cannot complete a non-active occurrence.")
    if resolved.status == SlotStatus.COMPLETED:
        raise ValueError("Occurrence is already completed.")
    assert resolved.effective_schedule is not None

    return OccurrenceStateRecord(
        occurrence_id=slot.occurrence_id,
        origin_coordinate=slot.origin_coordinate,
        origin_nominal_date=slot.origin_nominal_date,
        last_coordinate=slot.current_coordinate,
        disposition=LifecycleDisposition.ACTIVE,
        status=SlotStatus.COMPLETED,
        completed_at=utc_completed,
        completion_snapshot=resolved.effective_schedule,
        override_mask=state.override_mask if state is not None else frozenset(),
        override_title=state.override_title if state is not None else None,
        override_description=(
            state.override_description if state is not None else None
        ),
        override_category_id=(
            state.override_category_id if state is not None else None
        ),
        override_priority=state.override_priority if state is not None else None,
        override_effort=state.override_effort if state is not None else None,
        override_schedule=state.override_schedule if state is not None else None,
        reminder_mode=(
            state.reminder_mode if state is not None else OccurrenceReminderMode.INHERIT
        ),
        custom_reminder=state.custom_reminder if state is not None else None,
    )


def reopen_occurrence(
    slot: OccurrenceSlotIdentity,
    defaults: EffectiveSegmentDefaults,
    state: OccurrenceStateRecord | None,
    *,
    compact_if_default: bool = True,
) -> OccurrenceStateRecord | None:
    """Reopen a completed occurrence, clearing completion metadata while preserving
    its effective schedule (writing a grouped schedule override if necessary).
    """
    if state is None:
        raise ValueError("Cannot reopen a virtual pending occurrence.")
    if state.disposition != LifecycleDisposition.ACTIVE:
        raise ValueError("Cannot reopen a non-active occurrence.")
    if state.status != SlotStatus.COMPLETED:
        raise ValueError("Occurrence is not completed.")
    if state.occurrence_id != slot.occurrence_id:
        raise ValueError("state.occurrence_id must match slot.occurrence_id.")
    assert state.completion_snapshot is not None

    preserved_schedule = state.completion_snapshot
    if OverrideField.SCHEDULE in state.override_mask:
        unsnapshotted = state.override_schedule
    else:
        unsnapshotted = defaults.schedule_template.resolve(slot.origin_nominal_date)

    new_mask = set(state.override_mask)
    new_override_schedule = state.override_schedule

    if unsnapshotted != preserved_schedule:
        new_mask.add(OverrideField.SCHEDULE)
        new_override_schedule = preserved_schedule

    reopened = OccurrenceStateRecord(
        occurrence_id=slot.occurrence_id,
        origin_coordinate=slot.origin_coordinate,
        origin_nominal_date=slot.origin_nominal_date,
        last_coordinate=slot.current_coordinate,
        disposition=LifecycleDisposition.ACTIVE,
        status=SlotStatus.PENDING,
        completed_at=None,
        completion_snapshot=None,
        override_mask=frozenset(new_mask),
        override_title=state.override_title,
        override_description=state.override_description,
        override_category_id=state.override_category_id,
        override_priority=state.override_priority,
        override_effort=state.override_effort,
        override_schedule=new_override_schedule,
        reminder_mode=state.reminder_mode,
        custom_reminder=state.custom_reminder,
    )

    if compact_if_default and reopened.is_default_pending_compactable:
        return None
    return reopened


def edit_occurrence_overrides(
    slot: OccurrenceSlotIdentity,
    defaults: EffectiveSegmentDefaults,
    state: OccurrenceStateRecord | None,
    *,
    title: str | _UnsetType = UNSET,
    description: str | None | _UnsetType = UNSET,
    category_id: UUID | None | _UnsetType = UNSET,
    priority: PriorityLevel | None | _UnsetType = UNSET,
    effort: EffortLevel | None | _UnsetType = UNSET,
    schedule: OccurrenceSchedule | _UnsetType = UNSET,
    reminder_mode: OccurrenceReminderMode | _UnsetType = UNSET,
    custom_reminder: ReminderSpec | None | _UnsetType = UNSET,
    clear_override_fields: Iterable[OverrideField] = (),
    compact_if_default: bool = True,
) -> OccurrenceStateRecord | None:
    if state is not None and state.disposition != LifecycleDisposition.ACTIVE:
        raise ValueError("Cannot edit overrides on a non-active occurrence.")

    mask = set(state.override_mask) if state is not None else set()
    ov_title = state.override_title if state is not None else None
    ov_desc = state.override_description if state is not None else None
    ov_cat = state.override_category_id if state is not None else None
    ov_prio = state.override_priority if state is not None else None
    ov_effort = state.override_effort if state is not None else None
    ov_sched = state.override_schedule if state is not None else None
    status = state.status if state is not None else SlotStatus.PENDING
    completed_at = state.completed_at if state is not None else None
    snapshot = state.completion_snapshot if state is not None else None
    rm_mode = (
        state.reminder_mode if state is not None else OccurrenceReminderMode.INHERIT
    )
    rm_spec = state.custom_reminder if state is not None else None

    for field in clear_override_fields:
        if not isinstance(field, OverrideField):
            raise ValueError("clear_override_fields must contain OverrideField values.")
        mask.discard(field)
        if field == OverrideField.TITLE:
            ov_title = None
        elif field == OverrideField.DESCRIPTION:
            ov_desc = None
        elif field == OverrideField.CATEGORY:
            ov_cat = None
        elif field == OverrideField.PRIORITY:
            ov_prio = None
        elif field == OverrideField.EFFORT:
            ov_effort = None
        elif field == OverrideField.SCHEDULE:
            ov_sched = None

    if not isinstance(title, _UnsetType):
        mask.add(OverrideField.TITLE)
        ov_title = title
    if not isinstance(description, _UnsetType):
        mask.add(OverrideField.DESCRIPTION)
        ov_desc = description
    if not isinstance(category_id, _UnsetType):
        mask.add(OverrideField.CATEGORY)
        ov_cat = category_id
    if not isinstance(priority, _UnsetType):
        mask.add(OverrideField.PRIORITY)
        ov_prio = priority
    if not isinstance(effort, _UnsetType):
        mask.add(OverrideField.EFFORT)
        ov_effort = effort
    if not isinstance(schedule, _UnsetType):
        mask.add(OverrideField.SCHEDULE)
        ov_sched = schedule
        # Explicitly editing a completed occurrence's schedule updates override and
        # completion snapshot together while keeping completed status/timestamp.
        if status == SlotStatus.COMPLETED:
            snapshot = schedule

    if not isinstance(reminder_mode, _UnsetType):
        rm_mode = OccurrenceReminderMode(reminder_mode)
        if rm_mode != OccurrenceReminderMode.CUSTOM:
            rm_spec = None
    if not isinstance(custom_reminder, _UnsetType):
        rm_spec = custom_reminder

    updated = OccurrenceStateRecord(
        occurrence_id=slot.occurrence_id,
        origin_coordinate=slot.origin_coordinate,
        origin_nominal_date=slot.origin_nominal_date,
        last_coordinate=slot.current_coordinate,
        disposition=LifecycleDisposition.ACTIVE,
        status=status,
        completed_at=completed_at,
        completion_snapshot=snapshot,
        override_mask=frozenset(mask),
        override_title=ov_title,
        override_description=ov_desc,
        override_category_id=ov_cat,
        override_priority=ov_prio,
        override_effort=ov_effort,
        override_schedule=ov_sched,
        reminder_mode=rm_mode,
        custom_reminder=rm_spec,
    )
    # Validate full resolved compatibility (e.g. custom reminder matches schedule kind)
    resolve_occurrence(slot, defaults, updated)

    if compact_if_default and updated.is_default_pending_compactable:
        return None
    return updated


def update_segment_defaults(
    defaults: EffectiveSegmentDefaults,
    *,
    title: str | _UnsetType = UNSET,
    description: str | None | _UnsetType = UNSET,
    category_id: UUID | None | _UnsetType = UNSET,
    priority: PriorityLevel | None | _UnsetType = UNSET,
    effort: EffortLevel | None | _UnsetType = UNSET,
    schedule_template: ScheduleTemplate | _UnsetType = UNSET,
    reminder: SegmentReminderConfig | _UnsetType = UNSET,
) -> EffectiveSegmentDefaults:
    if not isinstance(defaults, EffectiveSegmentDefaults):
        raise ValueError("defaults must be an EffectiveSegmentDefaults.")

    new_template = (
        defaults.schedule_template
        if isinstance(schedule_template, _UnsetType)
        else schedule_template
    )
    new_reminder = defaults.reminder if isinstance(reminder, _UnsetType) else reminder
    return EffectiveSegmentDefaults(
        title=defaults.title if isinstance(title, _UnsetType) else title,
        schedule_template=new_template,
        description=(
            defaults.description if isinstance(description, _UnsetType) else description
        ),
        category_id=(
            defaults.category_id if isinstance(category_id, _UnsetType) else category_id
        ),
        priority=(defaults.priority if isinstance(priority, _UnsetType) else priority),
        effort=defaults.effort if isinstance(effort, _UnsetType) else effort,
        reminder=new_reminder,
    )


def clear_category_references(
    defaults: EffectiveSegmentDefaults,
    states: Mapping[UUID, OccurrenceStateRecord],
    category_id: UUID,
) -> tuple[EffectiveSegmentDefaults, dict[UUID, OccurrenceStateRecord]]:
    """Atomically clear a deleted category from defaults and occurrence overrides
    while preserving explicit CATEGORY override masks.
    """
    target_cat = _validate_uuid(category_id, "category_id")
    updated_defaults = (
        update_segment_defaults(defaults, category_id=None)
        if defaults.category_id == target_cat
        else defaults
    )
    updated_states: dict[UUID, OccurrenceStateRecord] = {}
    for occ_id, record in states.items():
        if (
            record.disposition == LifecycleDisposition.ACTIVE
            and OverrideField.CATEGORY in record.override_mask
            and record.override_category_id == target_cat
        ):
            updated_states[occ_id] = OccurrenceStateRecord(
                occurrence_id=record.occurrence_id,
                origin_coordinate=record.origin_coordinate,
                origin_nominal_date=record.origin_nominal_date,
                last_coordinate=record.last_coordinate,
                disposition=record.disposition,
                status=record.status,
                completed_at=record.completed_at,
                completion_snapshot=record.completion_snapshot,
                override_mask=record.override_mask,
                override_title=record.override_title,
                override_description=record.override_description,
                override_category_id=None,
                override_priority=record.override_priority,
                override_effort=record.override_effort,
                override_schedule=record.override_schedule,
                reminder_mode=record.reminder_mode,
                custom_reminder=record.custom_reminder,
            )
        else:
            updated_states[occ_id] = record
    return updated_defaults, updated_states


def apply_structural_removal(
    removed_slots: Iterable[OccurrenceSlotIdentity],
    defaults: EffectiveSegmentDefaults,
    states: Mapping[UUID, OccurrenceStateRecord],
    *,
    as_of: datetime,
    display_timezone: str = "UTC",
    detached_task_ids: Mapping[UUID, UUID] | None = None,
) -> StructuralRemovalOutcome:
    """Apply structural removal preservation matrix to removed slots:
    - Protected slots (completed, overdue pending, currently active pending) detach
      into independent standalone tasks and leave clean DETACHED tombstones.
    - Unprotected future pending slots have their sparse overrides and custom
      reminders discarded so they never revive if the identity later returns.
    """
    now_utc = _validate_aware_utc_datetime(as_of, "as_of")
    _validate_iana_timezone(display_timezone, "display_timezone")
    task_id_map = detached_task_ids or {}

    updated_states = dict(states)
    detached_tasks: list[DetachedTaskSnapshot] = []
    detached_ids: list[UUID] = []
    discarded_ids: list[UUID] = []

    for slot in removed_slots:
        existing = updated_states.get(slot.occurrence_id)
        if existing is not None and existing.disposition != LifecycleDisposition.ACTIVE:
            # Already suppressed (excluded/detached): preserve tombstone as-is.
            continue

        resolved = resolve_occurrence(
            slot,
            defaults,
            existing,
            as_of=now_utc,
            display_timezone=display_timezone,
        )
        assert resolved.status is not None
        assert resolved.title is not None
        is_protected = (
            resolved.status == SlotStatus.COMPLETED
            or resolved.is_overdue
            or resolved.is_currently_active
        )

        if is_protected:
            if slot.occurrence_id not in task_id_map:
                raise ValueError(
                    "detached_task_ids must supply an independent task UUID for "
                    f"protected occurrence {slot.occurrence_id}."
                )
            new_task_id = _validate_uuid(
                task_id_map[slot.occurrence_id], "detached task_id"
            )
            detached_reminder = (
                resolved.effective_reminder
                if resolved.status == SlotStatus.PENDING
                else None
            )
            detached_tasks.append(
                DetachedTaskSnapshot(
                    task_id=new_task_id,
                    origin_occurrence_id=slot.occurrence_id,
                    origin_nominal_date=slot.origin_nominal_date,
                    status=resolved.status,
                    completed_at=resolved.completed_at,
                    title=resolved.title,
                    description=resolved.description,
                    category_id=resolved.category_id,
                    priority=resolved.priority,
                    effort=resolved.effort,
                    effective_schedule=resolved.effective_schedule,
                    effective_reminder=detached_reminder,
                )
            )
            updated_states[slot.occurrence_id] = make_suppression_tombstone(
                slot, LifecycleDisposition.DETACHED
            )
            detached_ids.append(slot.occurrence_id)
        else:
            # Discarded future pending slot: delete sparse overrides and custom
            # reminders completely so they never revive on later reintroduction.
            updated_states.pop(slot.occurrence_id, None)
            discarded_ids.append(slot.occurrence_id)

    return StructuralRemovalOutcome(
        updated_states=updated_states,
        detached_tasks=tuple(detached_tasks),
        detached_occurrence_ids=tuple(detached_ids),
        discarded_future_pending_ids=tuple(discarded_ids),
    )
