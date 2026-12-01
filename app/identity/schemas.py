"""Request and response schemas of the accounts endpoints (EPIC-01 spec 4.2 and 5.1).

Field names are `camelCase` in JSON (api-design.md, section 2). The rules of the input (email,
password length, display name) are checked by the behaviour cards, with the field codes of spec
2.5, so the schemas here carry no length or format constraint that would answer a plain
`request.invalid`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

ClientKind = Literal["web", "mobile", "desktop"]

_USER_ID = "6f1c1b0e-2f6a-4c55-9a59-0d2f7d1b0b01"
_SESSION_ID = "0b6a5d3e-8f1e-4a47-9e53-2c1d7a9e4f10"
_ACCESS_TOKEN = "eyJhbGciOiJFZERTQSJ9.eyJzdWIiOiI2ZjFjMWIwZSJ9.c2lnbmF0dXJl"  # noqa: S105
_REFRESH_TOKEN = "q3XJ0m5v9Zk1Lr8b2WcT7yNfHdPaE4sUoGiVtRxKzMw"  # noqa: S105
_PROFILE: dict[str, Any] = {
    "id": _USER_ID,
    "email": "lan@example.com",
    "displayName": "Lan Nguyen",
    "emailVerified": False,
    "createdAt": "2026-12-01T10:00:00Z",
}
_TOKENS: dict[str, Any] = {
    "accessToken": _ACCESS_TOKEN,
    "refreshToken": _REFRESH_TOKEN,
    "expiresIn": 900,
}


class Schema(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class StrictSchema(Schema):
    """A request body that refuses a property it does not name (`400 request.invalid`)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class RegisterRequest(StrictSchema):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "email": "lan@example.com",
                    "password": "correct horse battery",
                    "displayName": "Lan Nguyen",
                    "client": "mobile",
                }
            ]
        },
    )

    email: str
    password: str
    display_name: str
    client: ClientKind


class LoginRequest(StrictSchema):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"email": "lan@example.com", "password": "correct horse battery", "client": "web"}
            ]
        },
    )

    email: str
    password: str
    client: ClientKind


class RefreshRequest(StrictSchema):
    """Web sends the refresh token as a cookie, so `refreshToken` is `null` there."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        json_schema_extra={"examples": [{"refreshToken": _REFRESH_TOKEN}]},
    )

    refresh_token: str | None = None


class UserProfile(Schema):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, json_schema_extra={"examples": [_PROFILE]}
    )

    id: uuid.UUID
    email: str
    display_name: str
    email_verified: bool
    created_at: datetime


class TokenResponse(Schema):
    """The tokens of a refresh. For the client kind `web` the refresh token is set as a cookie and
    `refreshToken` is `null`."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, json_schema_extra={"examples": [_TOKENS]}
    )

    access_token: str
    refresh_token: str | None
    expires_in: int


class AuthResponse(TokenResponse):
    """What register (`201`) and sign-in (`200`) return."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        json_schema_extra={"examples": [{**_TOKENS, "user": _PROFILE}]},
    )

    user: UserProfile


class SessionItem(Schema):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        json_schema_extra={
            "examples": [
                {
                    "id": _SESSION_ID,
                    "name": "iPhone · TripMate app",
                    "current": True,
                    "lastUsedAt": "2026-12-01T10:05:00Z",
                    "createdAt": "2026-12-01T10:00:00Z",
                }
            ]
        },
    )

    id: uuid.UUID
    name: str
    current: bool
    last_used_at: datetime
    created_at: datetime


class SessionList(Schema):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        json_schema_extra={
            "examples": [
                {
                    "items": [
                        {
                            "id": _SESSION_ID,
                            "name": "iPhone · TripMate app",
                            "current": True,
                            "lastUsedAt": "2026-12-01T10:05:00Z",
                            "createdAt": "2026-12-01T10:00:00Z",
                        }
                    ],
                    "nextCursor": None,
                }
            ]
        },
    )

    items: list[SessionItem]
    next_cursor: str | None


class UpdateProfileRequest(StrictSchema):
    """The display name only: a body with `email` is `400 request.invalid` (spec 5.1)."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        json_schema_extra={"examples": [{"displayName": "Lan Nguyen"}]},
    )

    display_name: str


class PasswordResetRequest(StrictSchema):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        json_schema_extra={"examples": [{"email": "lan@example.com"}]},
    )

    email: str


class PasswordResetAccepted(Schema):
    """The same body for every email, whether or not an account exists (spec 2.6)."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        json_schema_extra={"examples": [{"status": "accepted"}]},
    )

    status: Literal["accepted"]


class PasswordResetConfirmRequest(StrictSchema):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        json_schema_extra={
            "examples": [
                {"token": "Vb2nQ8xLw0TzR4yHk7JdUe1CpS6aGfMo3IiNtYrXjZc", "password": "a new secret"}
            ]
        },
    )

    token: str
    password: str


class EmailVerificationRequest(StrictSchema):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        json_schema_extra={"examples": [{"token": "Vb2nQ8xLw0TzR4yHk7JdUe1CpS6aGfMo3IiNtYrXjZc"}]},
    )

    token: str
