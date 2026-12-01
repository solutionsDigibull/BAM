"""The email outbox relay (ADR 0048, E-SMTP.5): the worker side of the invitation email.

The API queues a message in `email_outbox` and never opens SMTP. `relay.py` is a Temporal Schedule
that drains the outbox through `sbam_api.email.drain_outbox`, sending with `sbam_workers.mail`.
It registers itself (`registry.load_all` imports every module here); nothing in `pipeline/` or
`bootstrap.py` names it.
"""
