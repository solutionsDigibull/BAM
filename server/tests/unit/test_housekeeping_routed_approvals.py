"""The routed identity sweep (routing ON) runs the approval-retention routine: the approved purge runs."""

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from sbam_workers.identity import housekeeping

NOW = datetime(2026, 12, 11, tzinfo=UTC)


class FakePlatform:
    calls: ClassVar[list[tuple[Any, ...]]] = []
    closed = False

    @classmethod
    def from_config(cls, path: Path) -> "FakePlatform":
        return cls()

    def expire_invitations(self, now: datetime) -> int:
        self.calls.append(("expire", now))
        return 2

    def purge_email_outbox(self, now: datetime, delivered: int, failed: int) -> int:
        self.calls.append(("outbox", delivered, failed))
        return 3

    def purge_account_approvals(self, now: datetime, retain_days: int) -> int:
        self.calls.append(("approvals", retain_days))
        return 4

    def close(self) -> None:
        FakePlatform.closed = True


def test_the_routed_sweep_purges_stale_approvals_with_the_reviewed_retention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = SimpleNamespace(
        db_routing="on",
        platform_jobs_config=Path("/unused"),
        sbam_outbox_retention_days=30,
        sbam_outbox_failed_retention_days=90,
    )
    monkeypatch.setattr(housekeeping, "WorkerSettings", lambda: settings)
    monkeypatch.setattr("sbam_api.db.platform_access.PlatformJobs", FakePlatform)
    FakePlatform.calls = []
    result = (
        housekeeping.sweep.__wrapped__(NOW)
        if hasattr(housekeeping.sweep, "__wrapped__")
        else housekeeping.sweep(NOW)
    )
    assert (result.invitations_expired, result.outbox_purged, result.approvals_purged) == (2, 3, 4)
    assert (
        "approvals",
        housekeeping.APPROVAL_RETENTION_DAYS,
    ) in FakePlatform.calls and housekeeping.APPROVAL_RETENTION_DAYS >= 7
    assert FakePlatform.closed
