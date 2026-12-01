"""The error codes of EPIC-01 spec 2.5, and how the contract lists them (spec 5.1).

An error response of an operation carries one named example per code it can return, keyed by the
code; the `400` example carries the field codes in `fields`. The codes are only listed here for the
contract. A behaviour card registers a code in the backend's list (`registry.add_error_codes`)
when it first returns it; B0 registers none.
"""

from __future__ import annotations

from typing import Any

from app.platform.errors import (
    NOT_SIGNED_IN,
    RATE_LIMITED,
    REQUEST_INVALID,
    TOKEN_EXPIRED,
    ErrorResponse,
)

INVALID_CREDENTIALS = "auth.invalid_credentials"
SESSION_ENDED = "auth.session_ended"
ORIGIN_REFUSED = "auth.origin_refused"
SESSION_NOT_FOUND = "auth.session_not_found"
EMAIL_TAKEN = "auth.email_taken"
LINK_EXPIRED = "auth.link_expired"
SESSION_IS_CURRENT = "auth.session_is_current"

# The field codes of `400 request.invalid`.
EMAIL_INVALID = "auth.email_invalid"
PASSWORD_TOO_SHORT = "auth.password_too_short"  # noqa: S105 (an error code)
PASSWORD_TOO_LONG = "auth.password_too_long"  # noqa: S105 (an error code)
PASSWORD_TOO_COMMON = "auth.password_too_common"  # noqa: S105 (an error code)
DISPLAY_NAME_INVALID = "profile.display_name_invalid"

REQUEST_ID_EXAMPLE = "01JD0000000000000000000000"

Fields = list[dict[str, str]]
Example = tuple[str, dict[str, Any] | None, Fields | None]


def field(name: str, code: str) -> dict[str, str]:
    return {"field": name, "code": code}


def example(
    code: str, *, params: dict[str, Any] | None = None, fields: Fields | None = None
) -> Example:
    return code, params, fields


def invalid(*fields: dict[str, str]) -> Example:
    """The `400 request.invalid` example, with the field codes of the operation."""
    return example(REQUEST_INVALID, fields=list(fields))


SIGNED_IN_401 = (example(NOT_SIGNED_IN), example(TOKEN_EXPIRED))
RATE_LIMITED_429 = example(RATE_LIMITED, params={"retryAfterSeconds": 60})

_DESCRIPTIONS = {
    400: "The request is not valid",
    401: "Not signed in, or the credentials or the session are refused",
    403: "Refused",
    404: "Not found",
    409: "Conflict",
    410: "Gone",
    422: "The request cannot be done now",
    429: "Too many requests",
}


def error_responses(*examples: tuple[int, Example]) -> dict[int | str, dict[str, Any]]:
    """The `responses` of a route: for each status, `ErrorResponse` and one example per code."""
    grouped: dict[int, dict[str, Any]] = {}
    for status, (code, params, fields) in examples:
        grouped.setdefault(status, {})[code] = {
            "summary": code,
            "value": {
                "error": {
                    "code": code,
                    "params": params or {},
                    "fields": fields,
                    "requestId": REQUEST_ID_EXAMPLE,
                }
            },
        }
    return {
        status: {
            "model": ErrorResponse,
            "description": _DESCRIPTIONS[status],
            "content": {"application/json": {"examples": named}},
        }
        for status, named in grouped.items()
    }
