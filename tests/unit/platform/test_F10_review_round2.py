"""F10 round 2 (not locked): the Sentry scrub follows exception groups and long chains."""

from __future__ import annotations

from typing import Any

from sqlalchemy.exc import DBAPIError

from app.platform.logging import _linked_errors, scrub_database_errors

EMAIL = "ana@example.com"


class _OrigError(Exception):
    sqlstate = "23505"
    constraint_name = "users_email_key"
    table_name = "users"
    column_name = None


def _database_error() -> DBAPIError:
    orig = _OrigError(f"duplicate key\nDETAIL: Key (email)=({EMAIL}) already exists.")
    return DBAPIError("INSERT", {"e": EMAIL}, orig)


def _scrub(top: BaseException, entries: list[tuple[str, BaseException]]) -> dict[str, Any]:
    event = {
        "exception": {"values": [{"type": t, "value": str(e)} for t, e in entries]},
    }
    result = scrub_database_errors(event, {"exc_info": (type(top), top, None)})
    assert result is not None
    return result  # type: ignore[no-any-return]


def test_F10_R2_D1_database_error_inside_a_group_is_scrubbed() -> None:
    database = _database_error()
    group = ExceptionGroup("unhandled errors in a TaskGroup", [database])

    result = _scrub(group, [("ExceptionGroup", group), ("DBAPIError", database)])

    dumped = str(result)
    assert EMAIL not in dumped
    assert "already exists" not in dumped
    assert "23505" in dumped
    assert "users_email_key" in dumped


def test_F10_R2_D1_database_error_inside_a_nested_group_is_scrubbed() -> None:
    database = _database_error()
    inner = ExceptionGroup("inner", [database])
    outer = ExceptionGroup("outer", [inner])

    result = _scrub(
        outer,
        [("ExceptionGroup", outer), ("ExceptionGroup", inner), ("DBAPIError", database)],
    )

    dumped = str(result)
    assert EMAIL not in dumped
    assert "already exists" not in dumped
    assert "23505" in dumped


def test_F10_R2_D1_group_keeps_the_message_of_a_non_database_error() -> None:
    database = _database_error()
    plain = ValueError("keep me")
    group = ExceptionGroup("unhandled errors in a TaskGroup", [database, plain])

    result = _scrub(
        group, [("ExceptionGroup", group), ("DBAPIError", database), ("ValueError", plain)]
    )

    values = {v["type"]: v["value"] for v in result["exception"]["values"]}
    assert values["ValueError"] == "keep me"
    assert EMAIL not in str(result)
    assert "23505" in values["DBAPIError"]


def test_F10_R2_N1_database_error_wrapped_25_times_is_scrubbed() -> None:
    database = _database_error()
    top: BaseException = database
    entries: list[tuple[str, BaseException]] = [("DBAPIError", database)]
    for i in range(25):
        wrapper = RuntimeError(f"wrap {i}: {top}")
        wrapper.__cause__ = top
        top = wrapper
        entries.append(("RuntimeError", wrapper))
    entries.reverse()

    result = _scrub(top, entries)

    dumped = str(result)
    assert EMAIL not in dumped
    assert "already exists" not in dumped
    assert "23505" in dumped


def test_F10_R2_N1_cycle_in_the_chain_ends() -> None:
    first = RuntimeError("a")
    second = RuntimeError("b")
    first.__cause__ = second
    second.__cause__ = first

    assert len(_linked_errors(first)) == 2
