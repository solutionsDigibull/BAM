"""#1038 end to end: a sign-in with a redirect URI the client does not allow, on a real Keycloak
(the pinned image, a throwaway container, like A-18b), is imported, counted, exported over OTLP to
the obs stack's collector, and the Grafana rule `sbam-keycloak-invalid-redirect` goes to firing.

Needs Docker with the pinned Keycloak image AND `make up PROFILES=obs`; skips otherwise. The metric
is exported under the throwaway service name of the Grafana tests, so it is a dev-stack test: the
rule fires for the client `sbam-fde` for 5 minutes. Takes 2 to 4 minutes (rule interval + `for`).
"""

import secrets
import uuid
from collections.abc import Iterator

import httpx
import pytest
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from sbam_api.identity import keycloak_events

from .conftest import port
from .test_a18_keycloak_hardening import Keycloak
from .test_a18b_keycloak_events import ROLES, database, feed, grant, kc, run  # noqa: F401
from .test_grafana_alerts import SYNTH, wait_for
from .test_profiles import require

pytestmark = pytest.mark.integration


@pytest.fixture
def exporting(monkeypatch: pytest.MonkeyPatch) -> Iterator[MeterProvider]:
    """The importer's counters, exported to the local collector the way the worker does."""
    require("otel-collector")
    endpoint = f"http://127.0.0.1:{port('OTLP_HTTP_PORT', 4318)}/v1/metrics"
    provider = MeterProvider(
        resource=Resource.create({SERVICE_NAME: SYNTH}),
        metric_readers=[
            PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=endpoint, timeout=5), export_interval_millis=10_000
            )
        ],
    )
    meter = provider.get_meter("test_1038")
    monkeypatch.setattr(keycloak_events, "EVENTS", meter.create_counter("sbam_keycloak_events"))
    monkeypatch.setattr(
        keycloak_events, "ADMIN_EVENTS", meter.create_counter("sbam_keycloak_admin_events")
    )
    yield provider
    provider.shutdown()


def test_1038_t06_a_refused_redirect_uri_fires_the_alert(
    kc: Keycloak,  # noqa: F811 - imported fixture is registered from sibling test module
    exporting: MeterProvider,
) -> None:
    secret = secrets.token_hex(16)
    grant(kc, secret, ROLES)
    refused = httpx.get(
        f"{kc.base}/realms/bullm/protocol/openid-connect/auth",
        params={
            "client_id": "sbam-fde",
            "redirect_uri": "https://attacker.example/callback",
            "response_type": "code",
            "scope": "openid",
        },
        timeout=30,
    )
    assert refused.status_code == 400  # Keycloak shows an error page; no code leaves

    result = run(database(str(uuid.uuid4())), feed(kc, secret))
    assert result.failed_sources == [] and result.written >= 1

    wait_for("sbam-keycloak-invalid-redirect", "firing", 6 * 60, lambda: None)
