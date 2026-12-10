"""Runtime wiring of fixed-LOGIN routing (M3): trusted file-backed directory and local delivery.

`DB_ROUTING=off|shadow|on` (settings `db_routing`). Trusted startup configuration names the
immutable bindings (tenant, LOGIN, database, generation, purpose) and a directory of LOGIN secret
files; neither comes from a request. The file is re-read when its mtime changes so a new credential
generation can be introduced without a restart; an unreadable/invalid file fails CLOSED (no binding,
no fallback). The local file delivery is the disposable-environment adapter; production delivery
(OpenBao) implements the same `issue(binding) -> PrincipalCapability` contract.
"""

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sbam_api.tenancy.connection_budget import PrincipalConnectionBudget
from sbam_api.tenancy.principal_lifecycle import PgBackendTerminator
from sbam_api.tenancy.principal_pools import (
    PoolConfig,
    PrincipalPoolManager,
    StaticDirectory,
)
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalPurpose,
    PrincipalUnavailableError,
)
from sqlalchemy import URL


class FileRoutingConfig:
    """Parsed trusted configuration; `bindings()` and `capability()` are fail-closed."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._mtime: float | None = None
        self._cached: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        with self._lock:
            try:
                stat = self._path.stat()
                if self._cached is None or stat.st_mtime != self._mtime:
                    if stat.st_mode & 0o077:
                        raise PrincipalUnavailableError("routing configuration permissions unsafe")
                    data = json.loads(self._path.read_text())
                    if not isinstance(data, dict) or not isinstance(data.get("bindings"), list):
                        raise PrincipalUnavailableError("routing configuration invalid")
                    self._cached, self._mtime = data, stat.st_mtime
            except PrincipalUnavailableError:
                self._cached = None
                raise
            except (OSError, ValueError):
                self._cached = None
                raise PrincipalUnavailableError("routing configuration unavailable") from None
            if self._cached is None:
                raise PrincipalUnavailableError("routing configuration unavailable")
            return self._cached

    def bindings(self) -> frozenset[PrincipalBinding]:
        data = self._load()
        try:
            return frozenset(
                PrincipalBinding(
                    uuid.UUID(item["tenant_id"]),
                    item["login"],
                    item["database"],
                    int(item["generation"]),
                    PrincipalPurpose(item["purpose"]),
                )
                for item in data["bindings"]
            )
        except (KeyError, ValueError, TypeError):
            raise PrincipalUnavailableError("routing configuration invalid") from None

    def capability(self, binding: PrincipalBinding) -> PrincipalCapability:
        if binding not in self.bindings():
            raise PrincipalUnavailableError("database component delivery grant unavailable")
        data = self._load()
        secrets = Path(str(data.get("secrets_dir", "")))
        secret_file = secrets / binding.login
        try:
            if secret_file.stat().st_mode & 0o077:
                raise PrincipalUnavailableError("database credential permissions unsafe")
            password = secret_file.read_text().strip()
        except OSError:
            raise PrincipalUnavailableError("database component credential unavailable") from None
        if not password:
            raise PrincipalUnavailableError("database component credential unavailable")
        query = {"sslmode": str(data.get("sslmode", "verify-full"))}
        if data.get("sslrootcert"):
            query["sslrootcert"] = str(data["sslrootcert"])
        url = URL.create(
            "postgresql+psycopg",
            username=binding.login,
            password=password,
            host=str(data["host"]),
            port=int(data["port"]),
            database=binding.database,
            query=query,
        )
        now = datetime.now(UTC)
        return PrincipalCapability(binding, url, now, now + timedelta(seconds=60))

    def lifecycle_dsn(self) -> str | None:
        value = self._load().get("lifecycle_dsn_file")
        if not value:
            return None
        try:
            return Path(str(value)).read_text().strip() or None
        except OSError:
            return None


def build_manager(
    config_path: Path,
    *,
    process_budget: int,
    pool_size: int = 1,
    max_overflow: int = 1,
    idle_seconds: float = 120.0,
) -> PrincipalPoolManager:
    config = FileRoutingConfig(config_path)
    dsn = config.lifecycle_dsn()
    return PrincipalPoolManager(
        directory=StaticDirectory(config.bindings),
        issue=config.capability,
        shared_budget=PrincipalConnectionBudget(
            limit=process_budget, per_tenant_limit=max(1, process_budget // 2)
        ),
        config=PoolConfig(
            pool_size=pool_size, max_overflow=max_overflow, idle_seconds=idle_seconds
        ),
        terminator=PgBackendTerminator(dsn) if dsn else None,
    )
