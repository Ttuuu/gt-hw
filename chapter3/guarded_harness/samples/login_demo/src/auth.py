from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class UserSession:
    user_id: str
    expires_at: datetime


def session_is_valid(session: UserSession, now: datetime | None = None) -> bool:
    """Return whether a user session is still valid.

    BUG: this compares calendar dates, so a session that expired earlier today
    is incorrectly treated as valid until midnight.
    """
    current = now or datetime.now()
    return session.expires_at.date() >= current.date()
