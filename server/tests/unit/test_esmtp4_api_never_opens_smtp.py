"""E-SMTP.4: only the worker opens SMTP (ADR 0048). Nothing in the API imports `smtplib`, the
worker's mail package or an SMTP library, so an API request can never connect to a mail server or
hold the credentials. A static check on the source, so it holds for code no test happens to run."""

import re
from pathlib import Path

API = Path(__file__).resolve().parents[2] / "api" / "sbam_api"
FORBIDDEN = re.compile(
    r"^\s*(?:from|import)\s+(?:smtplib|aiosmtplib|sbam_workers\.mail|sbam_workers\s+import\s+mail)\b",
    re.M,
)


def test_esmtp4_t14_no_api_module_imports_an_smtp_client() -> None:
    offenders = [
        str(path.relative_to(API))
        for path in sorted(API.rglob("*.py"))
        if FORBIDDEN.search(path.read_text())
    ]
    assert offenders == []


def test_esmtp4_t15_the_check_itself_matches_what_it_forbids() -> None:
    for line in (
        "import smtplib",
        "from smtplib import SMTP",
        "from sbam_workers.mail.transport import X",
    ):
        assert FORBIDDEN.search(line), line
    assert not FORBIDDEN.search("# import smtplib in a comment\nx = 'smtplib'")
