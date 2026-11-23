"""Test helper for #609: the masters upload routes answer 202 only, so the many tests written
against the old synchronous answers drive the whole run in-process and read the result back.

`answer_like_before` posts with an `Idempotency-Key`, runs the activity directly with the input
the API handed to Temporal (as `scan_and_import` does on the worker), and returns an object shaped
like the old route answer: 200 with the `ImportReport`, 201 / 200 with the document, or the
problem's own status and body. Early refusals (413, 415, 400, 404, ...) pass through untouched.
"""

import json
import uuid
from typing import Any

from runs_db import FakeClient
from sbam_api.storage.factory import make_backend
from sbam_api.temporal.models import TemporalRun
from sbam_contracts.masters_scan import MastersScanInput
from sbam_workers.ingest.masters_scan import ClamdAt, ScanDeps, fail_for, scan_and_import
from temporalio.exceptions import ApplicationError


class Answer:
    def __init__(self, status_code: int, body: Any, headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self._body = body
        kind = "application/problem+json" if status_code >= 400 else "application/json"
        self.headers = {"content-type": kind, **(headers or {})}
        self.text = json.dumps(body)
        self.content = self.text.encode()

    def json(self) -> Any:
        return self._body


def answer_like_before(
    h: Any, path: str, token: str, files: dict[str, Any], data: dict[str, str]
) -> Any:
    state = h.client.app.state
    temporal = getattr(h, "temporal", None) or FakeClient()
    TemporalRun.__table__.create(h.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]
    h.temporal = temporal
    state.temporal = temporal
    sent = len(temporal.calls)
    res = h.call(
        "POST",
        path,
        token,
        files=files,
        data=data,
        headers={"Prefer": "respond-async", "Idempotency-Key": uuid.uuid4().hex},
    )
    if res.status_code != 202:
        return res
    inp = temporal.calls[sent]["arg"]
    assert isinstance(inp, MastersScanInput)
    settings = state.settings
    deps = ScanDeps(
        sessions=h.sessions,
        storage=make_backend(settings),
        clamd=ClamdAt(settings.clamav_host, settings.clamav_port, settings.clamav_timeout),
    )
    try:
        scan_and_import(deps, inp)
    except ApplicationError as error:
        if error.type != "ScanUnavailable":
            raise
        fail_for(deps, inp)  # what the workflow does when the retries are used up
    status = h.call("GET", f"/admin/masters/scans/{inp.scan_id}", token).json()
    if status["state"] == "FAILED":
        return Answer(status["error"]["status"], status["error"])
    if status["import_report"] is not None:
        return Answer(200, status["import_report"])
    document = status["document"]
    got = h.call("GET", f"/admin/master-documents/{document['id']}", token)
    return Answer(201 if status["created"] else 200, document, {"etag": got.headers["etag"]})
