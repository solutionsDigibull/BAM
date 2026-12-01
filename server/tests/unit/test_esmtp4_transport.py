"""E-SMTP.4: the SMTP transport. A recording fake for TLS order and error mapping, and a real local
socket server so the plain path runs through the real `smtplib`. No network beyond 127.0.0.1."""

import logging
import smtplib
import socket
import ssl
import threading
from email import message_from_bytes
from email.policy import default
from typing import Any, ClassVar

import pytest
from sbam_workers.mail.config import SmtpConfig
from sbam_workers.mail.transport import (
    PermanentSmtpError,
    SmtpTransport,
    TransientSmtpError,
)

PASSWORD = "s3cret-pw"  # noqa: S105 - a test value


def config(**kw: Any) -> SmtpConfig:
    base: dict[str, Any] = {
        "host": "smtp.mail.example",
        "port": 587,
        "sender": "no-reply@sbam.example",
        "sender_name": "SBAM",
        "security": "starttls",
        "user": "mailer",
        "password": PASSWORD,
    }
    return SmtpConfig(**{**base, **kw})


class FakeSMTP:
    """Stands in for smtplib.SMTP / SMTP_SSL: records the order of calls, can fail on demand."""

    instances: ClassVar[list["FakeSMTP"]] = []
    fail: ClassVar[dict[str, BaseException]] = {}

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.calls: list[tuple[str, Any]] = [("connect", (host, port, sorted(kwargs)))]
        self.kwargs = kwargs
        self.message: Any = None
        FakeSMTP.instances.append(self)

    def _do(self, name: str, detail: Any = None) -> None:
        self.calls.append((name, detail))
        if name in FakeSMTP.fail:
            raise FakeSMTP.fail[name]

    def ehlo(self) -> None:
        self._do("ehlo")

    def starttls(self, context: ssl.SSLContext) -> None:
        self._do("starttls", context)

    def login(self, user: str, password: str) -> None:
        self._do("login", user)

    def send_message(self, message: Any) -> None:
        self.message = message
        self._do("send")

    def close(self) -> None:
        self.calls.append(("close", None))

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append(("quit", None))

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


@pytest.fixture(autouse=True)
def reset_fake() -> None:
    FakeSMTP.instances = []
    FakeSMTP.fail = {}


def transport(cfg: SmtpConfig) -> SmtpTransport:
    return SmtpTransport(cfg, smtp_class=FakeSMTP, smtp_ssl_class=FakeSMTP)  # type: ignore[arg-type]


def send(t: SmtpTransport, **kw: Any) -> None:
    t.send(**{"to": "new.user@customer.example", "subject": "Invited", "text": "hi", **kw})


def test_esmtp4_t01_starttls_upgrades_before_it_authenticates_and_sends() -> None:
    send(transport(config()))
    assert FakeSMTP.instances[0].names() == [
        "connect",
        "ehlo",
        "starttls",
        "ehlo",
        "login",
        "send",
        "quit",
    ]


def test_esmtp4_t02_implicit_tls_connects_encrypted_and_skips_starttls() -> None:
    send(transport(config(security="tls", port=465)))
    server = FakeSMTP.instances[0]
    assert "starttls" not in server.names() and server.names()[-3:] == ["login", "send", "quit"]
    assert "context" in server.calls[0][1][2]  # the TLS context is passed to the connection


def test_esmtp4_t03_certificates_are_verified() -> None:
    send(transport(config()))
    context = next(c[1] for c in FakeSMTP.instances[0].calls if c[0] == "starttls")
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True


def test_esmtp4_t04_no_login_for_a_relay_with_no_credentials() -> None:
    send(transport(config(user=None, password=None, relay=True)))
    assert "login" not in FakeSMTP.instances[0].names()


def test_esmtp4_t05_security_none_is_plain_with_no_starttls() -> None:
    send(transport(config(security="none", user=None, password=None, port=1025)))
    assert FakeSMTP.instances[0].names() == ["connect", "ehlo", "send", "quit"]


def test_esmtp4_t06_the_server_does_not_offer_starttls_never_falls_back_to_plain() -> None:
    FakeSMTP.fail = {"starttls": smtplib.SMTPNotSupportedError("STARTTLS extension not supported")}
    with pytest.raises(PermanentSmtpError) as caught:
        send(transport(config()))
    assert caught.value.kind == "tls"
    names = FakeSMTP.instances[0].names()
    assert "login" not in names and "send" not in names and "close" in names  # no credentials sent


def test_esmtp4_t06b_a_failed_certificate_check_is_permanent_and_sends_nothing() -> None:
    FakeSMTP.fail = {"starttls": ssl.SSLCertVerificationError("bad cert for smtp.mail.example")}
    with pytest.raises(PermanentSmtpError) as caught:
        send(transport(config()))
    assert caught.value.kind == "tls" and "login" not in FakeSMTP.instances[0].names()


@pytest.mark.parametrize(
    ("failure", "step", "error", "kind", "code"),
    [
        (
            smtplib.SMTPAuthenticationError(535, b"5.7.8 bad credentials for mailer"),
            "login",
            PermanentSmtpError,
            "auth",
            535,
        ),
        (
            smtplib.SMTPRecipientsRefused({"new.user@customer.example": (550, b"no such user")}),
            "send",
            PermanentSmtpError,
            "recipient",
            None,
        ),
        (
            smtplib.SMTPDataError(554, b"rejected: new.user@customer.example"),
            "send",
            PermanentSmtpError,
            "rejected",
            554,
        ),
        (smtplib.SMTPDataError(451, b"try again later"), "send", TransientSmtpError, "busy", 451),
        (smtplib.SMTPServerDisconnected("gone"), "send", TransientSmtpError, "connection", None),
        (TimeoutError("timed out"), "send", TransientSmtpError, "connection", None),
        (ConnectionRefusedError("refused"), "ehlo", TransientSmtpError, "connection", None),
        (socket.gaierror("name not known"), "ehlo", TransientSmtpError, "connection", None),
        (ssl.SSLError("handshake failure"), "starttls", TransientSmtpError, "connection", None),
    ],
)
def test_esmtp4_t07_errors_are_classified_and_carry_no_server_text(
    failure: BaseException, step: str, error: type, kind: str, code: int | None
) -> None:
    FakeSMTP.fail = {step: failure}
    with pytest.raises(error) as caught:
        send(transport(config()))
    assert caught.value.kind == kind  # type: ignore[attr-defined]
    assert caught.value.code == code  # type: ignore[attr-defined]
    shown = str(caught.value) + repr(caught.value)
    for secret in ("customer.example", "mailer", PASSWORD, "bad credentials"):
        assert secret not in shown


def test_esmtp4_t08_the_message_has_the_expected_headers_and_both_parts() -> None:
    send(transport(config()), subject="You are invited", text="plain body", html="<p>html body</p>")
    message = FakeSMTP.instances[0].message
    assert message["To"] == "new.user@customer.example"
    assert message["Subject"] == "You are invited"
    assert message["From"] == "SBAM <no-reply@sbam.example>"
    assert message["Message-ID"].endswith("@sbam.example>") and message["Date"]
    plain, html = message.get_body(("plain",)), message.get_body(("html",))
    assert plain is not None and html is not None
    assert plain.get_content().strip() == "plain body"
    assert html.get_content().strip() == "<p>html body</p>"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("to", "a@b.example\r\nBcc: spy@evil.example"),
        ("to", "a@b.example\nBcc: spy@evil.example"),
        ("subject", "Hi\r\nBcc: spy@evil.example"),
        ("subject", "Hi\nX-Injected: 1"),
        ("subject", "Hi\0there"),
    ],
)
def test_esmtp4_t09_header_injection_is_refused_before_anything_connects(
    field: str, value: str
) -> None:
    with pytest.raises(PermanentSmtpError):
        send(transport(config()), **{field: value})
    assert FakeSMTP.instances == []  # not even a connection was opened


def test_esmtp4_t09b_an_injected_sender_name_is_refused() -> None:
    with pytest.raises(PermanentSmtpError):
        send(transport(config(sender_name="SBAM\r\nBcc: spy@evil.example")))
    assert FakeSMTP.instances == []


def test_esmtp4_t10_nothing_sensitive_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    send(transport(config()), subject="Secret subject", text="body with RAW-TOKEN")
    FakeSMTP.fail = {"send": smtplib.SMTPDataError(554, b"rejected new.user@customer.example")}
    with pytest.raises(PermanentSmtpError):
        send(transport(config()))
    logged = " ".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    for secret in (PASSWORD, "mailer", "customer.example", "Secret subject", "RAW-TOKEN"):
        assert secret not in logged
    assert "email sent" in logged


def test_esmtp4_t11_the_connection_is_closed_when_starttls_fails() -> None:
    FakeSMTP.fail = {"starttls": smtplib.SMTPNotSupportedError("no")}
    with pytest.raises(PermanentSmtpError):
        send(transport(config()))
    assert FakeSMTP.instances[0].names()[-1] == "close"


# --- the real smtplib against a local socket server (plain, no TLS) --------------------------


class MiniServer:
    """The smallest SMTP server that accepts one message: enough to run the real smtplib client."""

    def __init__(self) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.data = b""
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self) -> None:
        conn, _ = self.sock.accept()
        with conn:
            reader = conn.makefile("rb")
            conn.sendall(b"220 mini ESMTP\r\n")
            while line := reader.readline():
                cmd = line.strip().upper()
                if cmd.startswith(b"EHLO"):
                    conn.sendall(b"250 mini\r\n")
                elif cmd.startswith((b"MAIL", b"RCPT")):
                    conn.sendall(b"250 ok\r\n")
                elif cmd == b"DATA":
                    conn.sendall(b"354 go\r\n")
                    while (chunk := reader.readline()) and chunk != b".\r\n":
                        self.data += chunk
                    conn.sendall(b"250 queued\r\n")
                elif cmd == b"QUIT":
                    conn.sendall(b"221 bye\r\n")
                    return
                else:
                    conn.sendall(b"502 no\r\n")


def test_esmtp4_t12_the_real_smtplib_delivers_a_message_to_a_plain_local_server() -> None:
    server = MiniServer()
    cfg = config(host="127.0.0.1", port=server.port, security="none", user=None, password=None)
    SmtpTransport(cfg).send(
        to="new.user@customer.example", subject="Invited", text="plain", html="<p>h</p>"
    )
    server.thread.join(timeout=5)
    received = message_from_bytes(server.data, policy=default)
    assert received["Subject"] == "Invited" and received["To"] == "new.user@customer.example"
    html = received.get_body(("html",))
    assert html is not None and html.get_content().strip() == "<p>h</p>"


def test_esmtp4_t13_a_closed_port_is_a_transient_error() -> None:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # nothing listens here now
    cfg = config(host="127.0.0.1", port=port, security="none", user=None, password=None)
    with pytest.raises(TransientSmtpError) as caught:
        SmtpTransport(cfg).send(to="a@b.example", subject="s", text="t")
    assert caught.value.kind == "connection"
