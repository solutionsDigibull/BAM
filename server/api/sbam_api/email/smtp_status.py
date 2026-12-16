"""Advisory relay configuration projection; never reads SMTP settings or authenticates a relay.

Only the ingest worker writes this snapshot, after validating its own configuration. The API mounts
the directory read-only. Stale/unavailable data is unavailable, never evidence of no configuration.
"""

import os
import stat
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sbam_contracts.mail_status import MailConfigurationSnapshot

MAX_AGE = timedelta(seconds=120)  # existing relay ticks every 30 s


class MailStatusUnavailableError(ValueError):
    pass


def publish(path: Path, snapshot: MailConfigurationSnapshot) -> None:
    """Atomic, private, bounded metadata only. Caller owns the private output directory."""
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex)
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(snapshot.model_dump_json())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def read(path: Path, *, now: datetime | None = None) -> MailConfigurationSnapshot:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
            ):
                raise ValueError
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError
        snapshot = MailConfigurationSnapshot.model_validate_json(raw)
        age = (now or datetime.now(UTC)) - snapshot.observed_at
        if not timedelta(0) <= age <= MAX_AGE:
            raise ValueError
        if snapshot.configured and not (snapshot.host_set and snapshot.from_set):
            raise ValueError
        return snapshot
    except (OSError, ValueError, TypeError):
        raise MailStatusUnavailableError("SMTP configuration status is unavailable") from None
