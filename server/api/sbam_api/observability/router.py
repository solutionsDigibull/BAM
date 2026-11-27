"""`GET /admin/observability` (#1244): BAM's signals with their live configuration, then this
tenant's LLM usage per task slot (`llm_calls`, the same rule as the budgets: failed attempts count,
they were billed). Admin only; the usage is the caller's tenant only. Read-only.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sbam_contracts.observability import ObservabilitySignal, ObservabilityView
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, admin
from sbam_api.core.settings import Settings
from sbam_api.db.session import app_sessions
from sbam_api.llm.repository import LlmCallRepository

router = APIRouter(tags=["observability"])

Admin = Annotated[CurrentUser, Depends(admin)]

Usage = tuple[str, int, int, int, int, Decimal]  # alias, calls, failed, tokens in, tokens out, cost


def db(request: Request) -> Iterator[Session]:
    with app_sessions(request.app.state)() as session:
        yield session


Db = Annotated[Session, Depends(db)]


def _on(flag: object) -> str:
    return "Enabled" if flag else "Off"


def signals(settings: Settings, usage: list[Usage], today: str) -> list[ObservabilitySignal]:
    """The signal rows (fixed order), then one usage row per task slot, dearest first."""
    otlp = settings.otel_exporter_otlp_endpoint
    base: list[tuple[str, str, str, str]] = [
        (
            "Distributed tracing",
            (
                f"OpenTelemetry · OTLP export as {settings.otel_service_name}"
                if otlp
                else "OpenTelemetry · no OTLP endpoint set (OTEL_EXPORTER_OTLP_ENDPOINT)"
            ),
            "Platform-wide",
            _on(otlp),
        ),
        (
            "LLM call metering",
            "Every model call recorded in llm_calls: model, tokens, cost, outcome",
            "All workspaces",
            "Enabled",
        ),
        (
            "Audit log",
            "Every state change and admin action, append-only (audit_log)",
            "All workspaces",
            "Enabled",
        ),
        (
            "Health checks",
            "GET /preflight: database, storage, workflow engine, sign-in, model gateway"
            " · 60 s cache",
            "Platform-wide",
            "Enabled",
        ),
        (
            "Structured logs",
            f"JSON lines with tenant, project and correlation ids · level {settings.log_level}",
            "Platform-wide",
            "Enabled",
        ),
        (
            "Product analytics",
            (
                "PostHog events from the outbox"
                if settings.posthog_api_key
                else "PostHog not configured"
            ),
            "BuLLM web",
            _on(settings.posthog_api_key),
        ),
    ]
    rows = [
        ObservabilitySignal(
            id=f"OBS-{i:02d}",
            signal=name,
            configuration=config,
            scope=scope,
            owner="Admin",
            updated=today,
            status=status,  # type: ignore[arg-type]
        )
        for i, (name, config, scope, status) in enumerate(base, start=1)
    ]
    for alias, calls, failed, tokens_in, tokens_out, cost in usage:
        rows.append(
            ObservabilitySignal(
                id=f"OBS-{len(rows) + 1:02d}",
                signal=f"Token usage · {alias}",
                configuration=(
                    f"{calls} calls ({failed} failed) · {tokens_in + tokens_out:,} tokens "
                    f"({tokens_in:,} in, {tokens_out:,} out) · ${cost:.4f}"
                ),
                scope="This workspace",
                owner="Admin",
                updated=today,
                status="Enabled",
            )
        )
    return rows


@router.get("/admin/observability")
def observability(user: Admin, session: Db, request: Request) -> ObservabilityView:
    settings: Settings = request.app.state.settings
    usage = LlmCallRepository(session, user.context()).usage_by_alias()
    today = datetime.now(UTC).strftime("%d-%m-%Y")
    return ObservabilityView(rows=signals(settings, usage, today))
