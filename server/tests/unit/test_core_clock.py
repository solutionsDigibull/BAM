"""`aware` is the lenient naive-is-UTC helper shared by the API (SQLite drops the zone, Postgres
keeps it). The strict checks in identity/ refuse a naive time and are not built on it."""

from datetime import UTC, datetime, timedelta, timezone

from sbam_api.core.clock import aware, aware_or_none


def test_a_naive_time_is_taken_as_utc() -> None:
    naive = datetime(2026, 12, 10, 8, 30)
    assert aware(naive) == datetime(2026, 12, 10, 8, 30, tzinfo=UTC)
    assert aware(naive).tzinfo is UTC


def test_an_aware_time_is_returned_unchanged_in_its_own_zone() -> None:
    plus_two = timezone(timedelta(hours=2))
    value = datetime(2026, 12, 10, 8, 30, tzinfo=plus_two)
    assert aware(value) is value


def test_aware_or_none_passes_none_through() -> None:
    assert aware_or_none(None) is None
    assert aware_or_none(datetime(2026, 1, 1)) == datetime(2026, 1, 1, tzinfo=UTC)
