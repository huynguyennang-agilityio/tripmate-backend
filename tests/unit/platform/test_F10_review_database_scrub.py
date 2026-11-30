"""F10 round 1 (not locked): the Sentry `before_send` hook of database errors."""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import DBAPIError

from app.platform.logging import scrub_database_errors

EMAIL = "ana@example.com"


class _OrigError(Exception):
    sqlstate = "23505"
    constraint_name = "users_email_key"
    table_name = "users"
    column_name = None


def _event(error: BaseException, *types: str) -> dict[str, Any]:
    return {
        "exception": {
            "values": [{"type": t, "value": str(error)} for t in types],
        }
    }


def test_F10_R1_DB4_wrapped_database_error_is_summarised_in_every_link() -> None:
    orig = _OrigError(f"duplicate key\nDETAIL: Key (email)=({EMAIL}) already exists.")
    try:
        try:
            raise DBAPIError("INSERT", {"e": EMAIL}, orig)
        except DBAPIError as inner:
            raise RuntimeError(f"save failed: {inner}") from inner
    except RuntimeError as outer:
        event = {
            "exception": {
                "values": [
                    {"type": "DBAPIError", "value": str(outer.__cause__)},
                    {"type": "RuntimeError", "value": str(outer)},
                ]
            }
        }
        result = scrub_database_errors(event, {"exc_info": (type(outer), outer, None)})

    dumped = str(result)
    assert EMAIL not in dumped
    assert "already exists" not in dumped
    assert "23505" in dumped
    assert "users_email_key" in dumped


def test_F10_R1_DB5_plain_error_is_untouched() -> None:
    error = ValueError("boom 123")
    event = _event(error, "ValueError")
    assert scrub_database_errors(event, {"exc_info": (ValueError, error, None)}) is event
    assert event["exception"]["values"][0]["value"] == "boom 123"
