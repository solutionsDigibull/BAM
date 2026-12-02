"""#1332: collection and application logging must not depend on a private stack/capture."""

import io
import logging
from pathlib import Path

import pytest
from conftest import application_logging_state
from integration import test_rbac_keycloak as rbac
from sbam_api.core.logging import configure_logging


@pytest.mark.parametrize("smtp", [None, "smtp.example.test"])
def test_reg_t01_mail_config_collects_without_private_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, smtp: str | None
) -> None:
    monkeypatch.setattr(rbac, "ENV_FILE", str(tmp_path / "absent.env"))
    monkeypatch.delenv("SBAM_SMTP_HOST", raising=False)
    if smtp:
        monkeypatch.setenv("SBAM_SMTP_HOST", smtp)
    assert rbac.mail_server_configured() is bool(smtp)


def test_reg_t01_mail_config_reads_stack_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "stack.env"
    path.write_text("SBAM_SMTP_HOST=mail.example.test\n", encoding="utf-8")
    monkeypatch.setattr(rbac, "ENV_FILE", str(path))
    monkeypatch.delenv("SBAM_SMTP_HOST", raising=False)
    assert rbac.mail_server_configured()


def test_reg_t03_application_logger_does_not_retain_closed_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    capture = io.StringIO()
    with monkeypatch.context() as scoped:
        scoped.setattr("sys.stdout", capture)
        with application_logging_state():
            configure_logging("DEBUG")
            logging.getLogger("sbam_api.regression").info("during capture")
            assert "during capture" in capture.getvalue()
    capture.close()
    assert root.handlers == handlers and root.level == level
    # A surviving app handler would try to write to the closed capture stream here.
    logging.getLogger("sbam_api.regression").warning("after capture")
