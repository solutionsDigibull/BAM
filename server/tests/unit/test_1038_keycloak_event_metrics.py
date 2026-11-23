"""#1038: every new Keycloak event is counted for the operator alerts, before the audit log's cap,
once (a re-read window counts nothing again), with bounded labels and no user, tenant or address."""

from collections.abc import Iterator
from typing import Any

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader, NumberDataPoint
from sbam_api.identity import keycloak_events
from sbam_api.identity.keycloak_events import MAX_PER_SOURCE
from sqlalchemy.orm import Session, sessionmaker
from test_a18b_keycloak_events import (  # noqa: F401 - `sessions` is a fixture
    Feed,
    login_error,
    role_change,
    rows,
    run,
    sessions,
)


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemoryMetricReader]:
    found = InMemoryMetricReader()
    meter = MeterProvider(metric_readers=[found]).get_meter("test")
    monkeypatch.setattr(keycloak_events, "EVENTS", meter.create_counter("sbam_keycloak_events"))
    monkeypatch.setattr(
        keycloak_events, "ADMIN_EVENTS", meter.create_counter("sbam_keycloak_admin_events")
    )
    yield found


def counted(reader: InMemoryMetricReader, name: str) -> dict[tuple[tuple[str, Any], ...], int]:
    data = reader.get_metrics_data()
    out: dict[tuple[tuple[str, Any], ...], int] = {}
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                if metric.name == name:
                    for point in metric.data.data_points:
                        assert isinstance(point, NumberDataPoint)
                        out[tuple(sorted((point.attributes or {}).items()))] = int(point.value)
    return out


def test_1038_t03_a_burst_of_failed_logins_counts_every_one_not_the_cap(
    sessions: sessionmaker[Session],  # noqa: F811 - the fixture imported above
    reader: InMemoryMetricReader,
) -> None:
    burst = 3 * MAX_PER_SOURCE
    result = run(sessions, Feed([login_error(n) for n in range(burst)]))
    assert result.suppressed == burst - MAX_PER_SOURCE  # the audit log keeps the cap
    labels = (
        ("client", "sbam-admin"),
        ("error", "invalid_user_credentials"),
        ("type", "LOGIN_ERROR"),
    )
    assert counted(reader, "sbam_keycloak_events") == {labels: burst}


def test_1038_t04_a_re_read_window_counts_nothing_again(
    sessions: sessionmaker[Session],  # noqa: F811 - the fixture imported above
    reader: InMemoryMetricReader,
) -> None:
    feed = Feed([login_error(1)], [role_change(1)])
    run(sessions, feed)
    run(sessions, feed)  # the next run reads the same window (OVERLAP)
    assert list(counted(reader, "sbam_keycloak_events").values()) == [1]
    assert counted(reader, "sbam_keycloak_admin_events") == {
        (("client", "c"), ("operation", "CREATE"), ("resource", "REALM_ROLE_MAPPING")): 1
    }


def test_1038_t05_labels_are_bounded_and_carry_no_person(
    sessions: sessionmaker[Session],  # noqa: F811 - the fixture imported above
    reader: InMemoryMetricReader,
) -> None:
    probe = login_error(1, clientId="x" * 500, error="client_not_found")
    redirect = login_error(2, error="invalid_redirect_uri")
    anonymous = login_error(3, clientId=None, user=None)
    run(sessions, Feed([probe, redirect, anonymous]))
    found = counted(reader, "sbam_keycloak_events")
    labels = [dict(k) for k in found]
    assert {"type", "client", "error"} == set().union(*labels)
    clients = {la["client"] for la in labels}
    assert clients == {"unknown", "sbam-admin"}  # a made-up client_id is not a series
    assert {la["error"] for la in labels} >= {"client_not_found", "invalid_redirect_uri"}
    dump = repr(found)
    assert "203.0.113" not in dump and "Passw0rd" not in dump
    assert len(rows(sessions)) == 3
