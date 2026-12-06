from datetime import datetime, timedelta

from src.auth import UserSession, session_is_valid


def test_session_expires_at_exact_timestamp():
    now = datetime(2026, 1, 1, 12, 0, 0)
    session = UserSession("u-1", now - timedelta(seconds=1))
    assert session_is_valid(session, now=now) is False


def test_valid_session_is_accepted_before_expiry():
    now = datetime(2026, 1, 1, 12, 0, 0)
    session = UserSession("u-1", now + timedelta(minutes=5))
    assert session_is_valid(session, now=now) is True
