"""Outgoing email for the worker (ADR 0048). Only the worker opens SMTP and holds the credentials;
the API enqueues a message and never imports this package.

    config.py     `SBAM_SMTP_*` -> `SmtpConfig`, validated (stricter when deployed)
    templates.py  the template-name allow-list and the sandboxed Jinja2 render
    transport.py  `SmtpTransport`: connect, STARTTLS or implicit TLS, authenticate, send

No provider is named anywhere: any server that speaks SMTP works, Mailpit locally included.
"""
