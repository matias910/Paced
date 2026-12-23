from datetime import date, datetime
from uuid import UUID, uuid5


def derive_occurrence_identity(
    origin_segment_id: UUID,
    original_nominal_date: date,
) -> UUID:
    if not isinstance(origin_segment_id, UUID):
        raise ValueError("origin_segment_id must be a UUID.")
    if isinstance(original_nominal_date, datetime) or not isinstance(
        original_nominal_date, date
    ):
        raise ValueError("original_nominal_date must be a calendar date.")

    return uuid5(origin_segment_id, original_nominal_date.isoformat())
