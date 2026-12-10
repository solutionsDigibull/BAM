"""Time helpers shared across the API."""

from datetime import UTC, datetime


def aware(value: datetime) -> datetime:
    """`value` as an aware UTC time. A naive one is taken to already be UTC: SQLite (the unit tests)
    drops the zone that Postgres keeps. Lenient on purpose; code that must REFUSE a naive time (the
    identity checks) does not use this."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def aware_or_none(value: datetime | None) -> datetime | None:
    """`aware`, passing None through."""
    return None if value is None else aware(value)
