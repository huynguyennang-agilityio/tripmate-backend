"""Helpers of the B0 tests: the endpoints of EPIC-01 spec 4.2 and what the contract says of them.

The interface they rely on is in tests/INTERFACE.md, section "B0: Accounts contract stub".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PUBLIC = "public"
SIGNED_IN = "signed_in"

# The Idempotency-Key column of spec 4.2 (and 5.1); None where 4.2 writes "--".
KEY_REQUIRED = "required"
KEY_NOT_TAKEN = "not taken"

IDEMPOTENCY_KEY = "Idempotency-Key"
STUB_MARK = "x-stub"
ERROR_REF = {"$ref": "#/components/schemas/ErrorResponse"}
NOT_IMPLEMENTED = "server.not_implemented"
NOT_SIGNED_IN = "auth.not_signed_in"
REQUEST_INVALID = "request.invalid"
ERROR_KEYS = {"code", "params", "fields", "requestId"}

# The client kinds of spec 5.1.
CLIENT_KINDS = {"web", "mobile", "desktop"}


@dataclass(frozen=True)
class Endpoint:
    method: str
    path: str
    requirement: str
    access: str
    key: str | None = None
    # The success status spec 4.2 gives; None where it gives none.
    success: int | None = None

    @property
    def name(self) -> str:
        return f"{self.method} {self.path}"

    def url(self, session_id: str) -> str:
        return self.path.replace("{id}", session_id)


# Every endpoint of spec 4.2 except `GET /v1/me/readiness-summary` (EPIC-13). The method and the
# path are exactly those of 4.2; the requirement is the one api-design.md, section 3.1, gives.
ENDPOINTS: tuple[Endpoint, ...] = (
    Endpoint("POST", "/v1/auth/register", "AUTH-01", PUBLIC, KEY_REQUIRED, 201),
    Endpoint("POST", "/v1/auth/login", "AUTH-01", PUBLIC, KEY_NOT_TAKEN),
    Endpoint("POST", "/v1/auth/refresh", "AUTH-02", PUBLIC, KEY_NOT_TAKEN),
    Endpoint("POST", "/v1/auth/logout", "AUTH-02", SIGNED_IN),
    Endpoint("GET", "/v1/auth/sessions", "AUTH-02", SIGNED_IN),
    Endpoint("DELETE", "/v1/auth/sessions/{id}", "AUTH-02", SIGNED_IN, None, 204),
    Endpoint("POST", "/v1/auth/sessions/end-others", "AUTH-02", SIGNED_IN, None, 204),
    Endpoint("GET", "/v1/me", "AUTH-03", SIGNED_IN),
    Endpoint("PATCH", "/v1/me", "AUTH-03", SIGNED_IN),
    Endpoint("POST", "/v1/auth/password-reset", "AUTH-06", PUBLIC, KEY_REQUIRED, 202),
    Endpoint("POST", "/v1/auth/password-reset/confirm", "AUTH-06", PUBLIC, KEY_NOT_TAKEN, 204),
    Endpoint("POST", "/v1/auth/email-verification", "AUTH-07", PUBLIC, KEY_NOT_TAKEN, 204),
    Endpoint("POST", "/v1/me/email-verification/resend", "AUTH-07", SIGNED_IN, KEY_REQUIRED, 204),
)


def endpoints(*, requirement: str | None = None, access: str | None = None) -> list[Endpoint]:
    return [
        e
        for e in ENDPOINTS
        if (requirement is None or e.requirement == requirement)
        and (access is None or e.access == access)
    ]


# -- Reading the contract ------------------------------------------------------------------


def resolve(contract: dict[str, Any], item: Any) -> Any:
    """Follow `$ref`s of the form `#/...`."""
    seen: set[str] = set()
    while isinstance(item, dict) and isinstance(item.get("$ref"), str):
        ref = item["$ref"]
        assert ref not in seen, f"a $ref loop at {ref}"
        seen.add(ref)
        node: Any = contract
        for part in ref.removeprefix("#/").split("/"):
            node = node[part]
        item = {**node, **{k: v for k, v in item.items() if k != "$ref"}}
    return item


def operation(contract: dict[str, Any], endpoint: Endpoint) -> dict[str, Any] | None:
    """The operation object of `endpoint` in the contract, or None when it is not there."""
    found = contract.get("paths", {}).get(endpoint.path, {}).get(endpoint.method.lower())
    return found if isinstance(found, dict) else None


def key_parameters(contract: dict[str, Any], op: dict[str, Any]) -> list[dict[str, Any]]:
    parameters = [resolve(contract, p) for p in op.get("parameters", [])]
    return [p for p in parameters if str(p.get("name", "")).lower() == IDEMPOTENCY_KEY.lower()]


def request_schema(contract: dict[str, Any], op: dict[str, Any]) -> dict[str, Any] | None:
    """The resolved `application/json` request body schema, or None when there is no body."""
    body = resolve(contract, op.get("requestBody"))
    if not isinstance(body, dict):
        return None
    media = body.get("content", {}).get("application/json")
    if media is None:
        return None
    schema: dict[str, Any] = resolve(contract, media.get("schema", {}))
    return schema


def has_example(contract: dict[str, Any], media: dict[str, Any]) -> bool:
    """An example on the media type, or on its schema (after `$ref`, or on an array's items)."""
    if "example" in media or media.get("examples"):
        return True
    schema = resolve(contract, media.get("schema"))
    for _ in range(8):
        if not isinstance(schema, dict):
            return False
        if schema.get("examples") or "example" in schema:
            return True
        if schema.get("type") != "array":
            return False
        schema = resolve(contract, schema.get("items"))
    return False


# -- A request body that the schema accepts ------------------------------------------------


def example_value(contract: dict[str, Any], schema: Any, where: str = "body") -> Any:
    """A value `schema` accepts: its first example, or one built from its keywords.

    Only the keywords below are understood; any other constraint (for example `pattern`)
    fails the test with its place, and the schema should then carry an example.
    """
    schema = resolve(contract, schema)
    assert isinstance(schema, dict), f"{where}: schema {schema!r}"
    if schema.get("examples"):
        return schema["examples"][0]
    if "example" in schema:
        return schema["example"]
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    for combined in ("anyOf", "oneOf", "allOf"):
        if combined in schema:
            options = [resolve(contract, o) for o in schema[combined]]
            usable = [o for o in options if o.get("type") != "null"] or options
            if combined == "allOf" and len(usable) > 1:
                merged: dict[str, Any] = {}
                for option in usable:
                    merged = {**merged, **option}
                return example_value(contract, merged, where)
            return example_value(contract, usable[0], where)
    assert "pattern" not in schema, (
        f"{where}: a `pattern` the test cannot satisfy; give the schema an example"
    )
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "null")
    if kind == "object" or (kind is None and "properties" in schema):
        properties = schema.get("properties", {})
        return {
            name: example_value(contract, properties[name], f"{where}.{name}")
            for name in schema.get("required", [])
        }
    if kind == "string":
        return _string(schema)
    if kind == "integer":
        return int(schema.get("minimum", 1))
    if kind == "number":
        return float(schema.get("minimum", 1))
    if kind == "boolean":
        return True
    if kind == "array":
        count = int(schema.get("minItems", 0))
        return [example_value(contract, schema.get("items", {}), f"{where}.0")] * count
    if kind == "null":
        return None
    raise AssertionError(f"{where}: a schema the test cannot build a value for: {schema}")


def _string(schema: dict[str, Any]) -> str:
    formats = {
        "email": "b0-probe@example.com",
        "uuid": "6f1c1b0e-2f6a-4c55-9a59-0d2f7d1b0b01",
        "date-time": "2026-12-01T10:00:00Z",
        "date": "2026-12-01",
    }
    value = formats.get(str(schema.get("format", "")), "b0 probe value")
    low, high = int(schema.get("minLength", 0)), schema.get("maxLength")
    if len(value) < low:
        value = value + "x" * (low - len(value))
    if high is not None and len(value) > int(high):
        value = value[: int(high)]
    return value


def request_body(contract: dict[str, Any], op: dict[str, Any], name: str) -> Any:
    """A body the operation's request schema accepts, or None when it takes no JSON body."""
    schema = request_schema(contract, op)
    if schema is None:
        return None
    return example_value(contract, schema, f"{name} body")


# -- The codes of spec 2.5 each operation returns ----------------------------------------------


@dataclass(frozen=True)
class Returns:
    """An error an operation returns: its status, its code, and for a `400` the field codes."""

    status: str
    code: str
    fields: frozenset[str] = frozenset()


EMAIL_FIELD = "auth.email_invalid"
SHORT_FIELD = "auth.password_too_short"
LONG_FIELD = "auth.password_too_long"
COMMON_FIELD = "auth.password_too_common"
DISPLAY_NAME_INVALID = "profile.display_name_invalid"
PASSWORD_RULES = frozenset({SHORT_FIELD, LONG_FIELD, COMMON_FIELD})

# For each operation, the codes of spec 2.5 it returns, taken only from the documents named in
# each row's comment. An operation may list more examples than these; the test does not forbid
# them. Left out because no document says which operation returns them: a malformed email on
# sign-in or on the reset request (2.2 and 2.6 name no field rule there), the password rules on
# sign-in, and `400 request.invalid` for a malformed `{id}` of `DELETE /v1/auth/sessions/{id}`
# (2.5 answers an unknown ID with `404 auth.session_not_found`).
# "Body" rows: api-design.md, section 4.1, "a body that breaks its schema ... returns
# `400 request.invalid`", for the operations that spec 2.x and 4.2 say take a body.
CODES_BY_OPERATION: dict[str, tuple[Returns, ...]] = {
    "POST /v1/auth/register": (
        # Spec 2.1 (email, password of 10 to 128 characters not on the common list, display
        # name) and 2.5 (the field codes of `request.invalid`).
        Returns(
            "400",
            REQUEST_INVALID,
            frozenset({EMAIL_FIELD, DISPLAY_NAME_INVALID}) | PASSWORD_RULES,
        ),
        # Spec 2.5: "Register with an email that has an account"; 5.1 "Register says when an
        # email is taken".
        Returns("409", "auth.email_taken"),
    ),
    "POST /v1/auth/login": (
        # Body: spec 2.2 (email, password) and 4.2 (the client kind).
        Returns("400", REQUEST_INVALID),
        # Spec 2.2 and 2.5: wrong email or password.
        Returns("401", "auth.invalid_credentials"),
    ),
    "POST /v1/auth/refresh": (
        # Body: spec 4.2, "Mobile and Desktop send the token in the body".
        Returns("400", REQUEST_INVALID),
        # Spec 2.3 and 2.5: a refresh for a session that was ended or revoked; 5.1: also a
        # token that was never issued.
        Returns("401", "auth.session_ended"),
        # Spec 2.5 and 5.1: a Web refresh from another `Origin`.
        Returns("403", "auth.origin_refused"),
    ),
    "DELETE /v1/auth/sessions/{id}": (
        # Spec 2.5 and 5.1: another user's session or an unknown ID.
        Returns("404", "auth.session_not_found"),
        # Spec 2.3, 2.5 and 5.1: the current session.
        Returns("422", "auth.session_is_current"),
    ),
    "PATCH /v1/me": (
        # Spec 2.4: the display name is edited "with the rules of 2.1"; 2.5 its field code;
        # 5.1: a body with `email` is `400 request.invalid`.
        Returns("400", REQUEST_INVALID, frozenset({DISPLAY_NAME_INVALID})),
    ),
    "POST /v1/auth/password-reset": (
        # Body: spec 2.6, the request "asks for the email".
        Returns("400", REQUEST_INVALID),
    ),
    "POST /v1/auth/password-reset/confirm": (
        # Spec 2.6: "The new password follows the rules of 2.1"; 2.5 the field codes.
        Returns("400", REQUEST_INVALID, PASSWORD_RULES),
        # Spec 2.5 and 2.6: a reset link that is unknown, used, or expired.
        Returns("410", "auth.link_expired"),
    ),
    "POST /v1/auth/email-verification": (
        # Body: spec 4.2, "The link's token, in the body".
        Returns("400", REQUEST_INVALID),
        # Spec 2.5: "A password reset or verification link that is unknown, used, or expired".
        Returns("410", "auth.link_expired"),
    ),
}
