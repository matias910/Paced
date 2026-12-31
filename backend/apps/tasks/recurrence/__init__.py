"""Production recurrence domain package (owned by `apps.tasks`).

Pure domain algorithms for ISO weekday adaptation, bounded rank/select
calendar generation, canonical UUIDv5 occurrence identity, and DST-safe
timed schedule resolution. Never imports from `verification`.
"""

from apps.tasks.recurrence.calendar import (
    MAX_INTERVAL,
    MAX_OCCURRENCES,
    MAX_TIMED_DURATION_MINUTES,
    MIN_INTERVAL,
    MIN_OCCURRENCES,
    RecurrenceRuleError,
    ResolvedRecurrenceRule,
    ResolvedTimedWindow,
    count_in_range,
    derive_occurrence_id,
    generate_dates_in_range,
    index_for_exact_date,
    lower_bound,
    nominal_date_at,
    resolve_rule,
    resolve_timed_occurrence,
    upper_bound,
)
from apps.tasks.recurrence.weekdays import (
    ISO_WEEKDAY_MAX,
    ISO_WEEKDAY_MIN,
    date_to_iso_weekday,
    iso_to_python_weekday,
    iso_to_python_weekdays,
    normalize_iso_weekdays,
    python_to_iso_weekday,
    python_to_iso_weekdays,
)

__all__ = [
    "ISO_WEEKDAY_MAX",
    "ISO_WEEKDAY_MIN",
    "MAX_INTERVAL",
    "MAX_OCCURRENCES",
    "MAX_TIMED_DURATION_MINUTES",
    "MIN_INTERVAL",
    "MIN_OCCURRENCES",
    "RecurrenceRuleError",
    "ResolvedRecurrenceRule",
    "ResolvedTimedWindow",
    "count_in_range",
    "date_to_iso_weekday",
    "derive_occurrence_id",
    "generate_dates_in_range",
    "index_for_exact_date",
    "iso_to_python_weekday",
    "iso_to_python_weekdays",
    "lower_bound",
    "nominal_date_at",
    "normalize_iso_weekdays",
    "python_to_iso_weekday",
    "python_to_iso_weekdays",
    "resolve_rule",
    "resolve_timed_occurrence",
    "upper_bound",
]
