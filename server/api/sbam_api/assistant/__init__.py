"""The FDE's assistant thread, stored per user and project so it follows the account to every
device (it used to live only in one browser tab)."""

from sbam_api.assistant.router import router

__all__ = ["router"]
