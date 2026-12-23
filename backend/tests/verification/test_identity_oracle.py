from datetime import date, datetime
from uuid import UUID

import pytest

from verification.recurrence.identity_oracle import derive_occurrence_identity

ORIGIN = UUID("12345678-1234-5678-1234-567812345678")
OTHER_ORIGIN = UUID("87654321-4321-8765-4321-876543218765")
NOMINAL_DATE = date(2027, 1, 11)
EXPECTED_UUID = UUID("1697573f-8ac4-5cf1-8168-5d8106870b56")


def test_known_reference_fixture() -> None:
    assert derive_occurrence_identity(ORIGIN, NOMINAL_DATE) == EXPECTED_UUID


def test_same_namespace_and_date_is_deterministic() -> None:
    first = derive_occurrence_identity(ORIGIN, NOMINAL_DATE)
    second = derive_occurrence_identity(ORIGIN, NOMINAL_DATE)
    assert first == second


def test_different_namespaces_same_date_produce_different_uuids() -> None:
    first = derive_occurrence_identity(ORIGIN, NOMINAL_DATE)
    second = derive_occurrence_identity(OTHER_ORIGIN, NOMINAL_DATE)
    assert first != second


def test_same_namespace_different_dates_produce_different_uuids() -> None:
    first = derive_occurrence_identity(ORIGIN, date(2027, 1, 11))
    second = derive_occurrence_identity(ORIGIN, date(2027, 1, 12))
    assert first != second


def test_generated_uuid_is_version_5() -> None:
    result = derive_occurrence_identity(ORIGIN, NOMINAL_DATE)
    assert result.version == 5


@pytest.mark.parametrize(
    ("origin_segment_id", "original_nominal_date"),
    [
        ("12345678-1234-5678-1234-567812345678", NOMINAL_DATE),
        (12345, NOMINAL_DATE),
        (None, NOMINAL_DATE),
        (ORIGIN, "2027-01-11"),
        (ORIGIN, datetime(2027, 1, 11, 10, 30)),
    ],
    ids=[
        "origin_string",
        "origin_int",
        "origin_none",
        "date_string",
        "date_datetime",
    ],
)
def test_invalid_inputs_raise_value_error(
    origin_segment_id: object,
    original_nominal_date: object,
) -> None:
    with pytest.raises(ValueError):
        derive_occurrence_identity(origin_segment_id, original_nominal_date)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "boundary_date",
    [date.min, date.max],
    ids=["date_min", "date_max"],
)
def test_calendar_boundary_dates_produce_valid_uuid5(boundary_date: date) -> None:
    result = derive_occurrence_identity(ORIGIN, boundary_date)
    assert isinstance(result, UUID)
    assert result.version == 5
