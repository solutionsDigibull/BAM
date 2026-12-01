"""The SMTP transport (ADR 0048): connect, encrypt, authenticate, send one message.

* **Encryption.** `tls` connects with implicit TLS; `starttls` upgrades the connection before it
  authenticates or sends anything. If the server does not offer STARTTLS the send fails
  (`PermanentSmtpError`, kind `tls`); it is **never** retried in plain text. Certificates and host
  names are verified (`ssl.create_default_context`). Only `none` (Mailpit, development) skips TLS.
* **Errors.** `TransientSmtpError` (a timeout, a refused connection, a 4xx reply) is worth
  retrying; `PermanentSmtpError` (a 5xx reply, a refused recipient, bad credentials, a certificate
  that does not verify, an invalid message) is not. They carry a `kind` and the SMTP `code`, never
  the server's text: it can hold the recipient's address.
* **No secrets in logs.** One info line per send names the host and port. The password, the
  addresses, the subject and the body are never logged.
* **Header injection.** CR, LF and NUL in an address, the subject or the sender name are refused
  before anything is sent.
"""

import logging
import smtplib
import ssl
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formataddr, make_msgid
from typing import Any

from sbam_workers.mail.config import SmtpConfig

log = logging.getLogger("sbam_workers.mail")
FORBIDDEN = ("\r", "\n", "\0")


class SmtpError(Exception):
    """A send failed. `kind` says why in a word; `code` is the SMTP reply code, if there was one."""

    def __init__(self, kind: str, code: int | None = None) -> None:
        super().__init__(f"smtp {kind}" + (f" ({code})" if code is not None else ""))
        self.kind = kind
        self.code = code


class TransientSmtpError(SmtpError):
    """Worth retrying later: the server was unreachable, slow or busy."""


class PermanentSmtpError(SmtpError):
    """Retrying will not help: the server or the message refused for good."""


def _single_line(value: str, what: str) -> str:
    if any(ch in value for ch in FORBIDDEN):
        raise PermanentSmtpError(f"invalid_{what}")
    return value


class SmtpTransport:
    def __init__(
        self,
        config: SmtpConfig,
        *,
        ssl_context: ssl.SSLContext | None = None,
        smtp_class: Callable[..., smtplib.SMTP] | None = None,
        smtp_ssl_class: Callable[..., smtplib.SMTP_SSL] | None = None,
    ) -> None:
        self.config = config
        self._context = ssl_context or ssl.create_default_context()
        self._smtp = smtp_class or smtplib.SMTP
        self._smtp_ssl = smtp_ssl_class or smtplib.SMTP_SSL

    def build(self, *, to: str, subject: str, text: str, html: str | None = None) -> EmailMessage:
        """The message, or `PermanentSmtpError` if an address or the subject is not one line."""
        cfg = self.config
        message = EmailMessage(policy=SMTP_POLICY)
        message["From"] = formataddr((_single_line(cfg.sender_name, "sender"), cfg.sender))
        message["To"] = _single_line(to, "recipient")
        message["Subject"] = _single_line(subject, "subject")
        message["Date"] = datetime.now(UTC)
        message["Message-ID"] = make_msgid(domain=cfg.sender.rsplit("@", 1)[-1])
        message.set_content(text)
        if html is not None:
            message.add_alternative(html, subtype="html")
        return message

    def send(self, *, to: str, subject: str, text: str, html: str | None = None) -> None:
        message = self.build(to=to, subject=subject, text=text, html=html)
        cfg = self.config
        try:
            with self._connect() as server:
                if cfg.authenticated:
                    assert cfg.user is not None and cfg.password is not None  # noqa: S101
                    server.login(cfg.user, cfg.password)
                server.send_message(message)
        except SmtpError:
            raise
        except smtplib.SMTPNotSupportedError:
            raise PermanentSmtpError("tls") from None  # no STARTTLS offered: never fall back
        except smtplib.SMTPAuthenticationError as exc:
            raise PermanentSmtpError("auth", exc.smtp_code) from None
        except smtplib.SMTPRecipientsRefused:
            raise PermanentSmtpError("recipient") from None
        except smtplib.SMTPResponseException as exc:
            code = exc.smtp_code
            kind = "rejected" if 500 <= code < 600 else "busy"
            error = PermanentSmtpError if 500 <= code < 600 else TransientSmtpError
            raise error(kind, code) from None
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, TimeoutError):
            raise TransientSmtpError("connection") from None
        except ssl.SSLCertVerificationError:
            raise PermanentSmtpError("tls") from None
        except (ssl.SSLError, OSError):
            raise TransientSmtpError("connection") from None
        log.info("email sent", extra={"smtp_host": cfg.host, "smtp_port": cfg.port})

    def _connect(self) -> smtplib.SMTP:
        cfg = self.config
        if cfg.security == "tls":
            return self._smtp_ssl(
                cfg.host, cfg.port, timeout=cfg.timeout_seconds, context=self._context
            )
        server = self._smtp(cfg.host, cfg.port, timeout=cfg.timeout_seconds)
        try:
            server.ehlo()
            if cfg.security == "starttls":
                server.starttls(context=self._context)
                server.ehlo()
        except BaseException:
            server.close()
            raise
        return server


def describe(config: SmtpConfig) -> dict[str, Any]:
    """What may be logged about the settings: no user, no password, no sender."""
    return {"host": config.host, "port": config.port, "security": config.security}
