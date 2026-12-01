"""The accounts endpoints of EPIC-01 spec 4.2, as stubs (card B0): the contract only, `501`.

Access and `Idempotency-Key` follow the table of spec 4.2 and the decisions of 5.1. A behaviour
card replaces a stub with its handler. No operation takes a user ID to read or edit a profile
(spec 2.4): the profile is the caller's, through `/v1/me`.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.identity import errors as e
from app.identity.schemas import (
    AuthResponse,
    EmailVerificationRequest,
    LoginRequest,
    PasswordResetAccepted,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    RefreshRequest,
    RegisterRequest,
    SessionList,
    TokenResponse,
    UpdateProfileRequest,
    UserProfile,
)
from app.platform.access import Caller, public, signed_in
from app.platform.contract import stub
from app.platform.idempotency import idempotent

router = APIRouter(tags=["identity"])

SignedIn = Annotated[Caller, Depends(signed_in)]


@stub(
    router,
    "POST",
    "/auth/register",
    status_code=201,
    response_model=AuthResponse,
    dependencies=[Depends(public), Depends(idempotent)],
    responses=e.error_responses(
        (
            400,
            e.invalid(
                e.field("email", e.EMAIL_INVALID),
                e.field("password", e.PASSWORD_TOO_SHORT),
                e.field("password", e.PASSWORD_TOO_LONG),
                e.field("password", e.PASSWORD_TOO_COMMON),
                e.field("displayName", e.DISPLAY_NAME_INVALID),
            ),
        ),
        (409, e.example(e.EMAIL_TAKEN)),
        (429, e.RATE_LIMITED_429),
    ),
)
async def register(body: RegisterRequest) -> AuthResponse:
    raise NotImplementedError  # a stub: its body never runs


@stub(
    router,
    "POST",
    "/auth/login",
    response_model=AuthResponse,
    dependencies=[Depends(public)],
    responses=e.error_responses(
        (400, e.invalid(e.field("email", "request.field_missing"))),
        (401, e.example(e.INVALID_CREDENTIALS)),
        (429, e.RATE_LIMITED_429),
    ),
)
async def login(body: LoginRequest) -> AuthResponse:
    raise NotImplementedError  # a stub: its body never runs


@stub(
    router,
    "POST",
    "/auth/refresh",
    response_model=TokenResponse,
    dependencies=[Depends(public)],
    responses=e.error_responses(
        (400, e.invalid(e.field("refreshToken", "request.field_missing"))),
        (401, e.example(e.SESSION_ENDED)),
        (403, e.example(e.ORIGIN_REFUSED)),
    ),
)
async def refresh(body: RefreshRequest) -> TokenResponse:
    raise NotImplementedError  # a stub: its body never runs


@stub(
    router,
    "POST",
    "/auth/logout",
    status_code=204,
    response_model=None,
    responses=e.error_responses(*[(401, item) for item in e.SIGNED_IN_401]),
)
async def logout(caller: SignedIn) -> None: ...


@stub(
    router,
    "GET",
    "/auth/sessions",
    response_model=SessionList,
    responses=e.error_responses(*[(401, item) for item in e.SIGNED_IN_401]),
)
async def list_sessions(caller: SignedIn) -> SessionList:
    raise NotImplementedError  # a stub: its body never runs


@stub(
    router,
    "DELETE",
    "/auth/sessions/{id}",
    status_code=204,
    response_model=None,
    responses=e.error_responses(
        *[(401, item) for item in e.SIGNED_IN_401],
        (404, e.example(e.SESSION_NOT_FOUND)),
        (422, e.example(e.SESSION_IS_CURRENT)),
    ),
)
async def end_session(id: uuid.UUID, caller: SignedIn) -> None: ...


@stub(
    router,
    "POST",
    "/auth/sessions/end-others",
    status_code=204,
    response_model=None,
    responses=e.error_responses(*[(401, item) for item in e.SIGNED_IN_401]),
)
async def end_other_sessions(caller: SignedIn) -> None: ...


@stub(
    router,
    "GET",
    "/me",
    response_model=UserProfile,
    responses=e.error_responses(*[(401, item) for item in e.SIGNED_IN_401]),
)
async def get_me(caller: SignedIn) -> UserProfile:
    raise NotImplementedError  # a stub: its body never runs


@stub(
    router,
    "PATCH",
    "/me",
    response_model=UserProfile,
    responses=e.error_responses(
        (400, e.invalid(e.field("displayName", e.DISPLAY_NAME_INVALID))),
        *[(401, item) for item in e.SIGNED_IN_401],
    ),
)
async def update_me(body: UpdateProfileRequest, caller: SignedIn) -> UserProfile:
    raise NotImplementedError  # a stub: its body never runs


@stub(
    router,
    "POST",
    "/auth/password-reset",
    status_code=202,
    response_model=PasswordResetAccepted,
    dependencies=[Depends(public), Depends(idempotent)],
    responses=e.error_responses(
        (400, e.invalid(e.field("email", e.EMAIL_INVALID))),
        (429, e.RATE_LIMITED_429),
    ),
)
async def request_password_reset(body: PasswordResetRequest) -> PasswordResetAccepted:
    raise NotImplementedError  # a stub: its body never runs


@stub(
    router,
    "POST",
    "/auth/password-reset/confirm",
    status_code=204,
    response_model=None,
    dependencies=[Depends(public)],
    responses=e.error_responses(
        (
            400,
            e.invalid(
                e.field("password", e.PASSWORD_TOO_SHORT),
                e.field("password", e.PASSWORD_TOO_LONG),
                e.field("password", e.PASSWORD_TOO_COMMON),
            ),
        ),
        (410, e.example(e.LINK_EXPIRED)),
    ),
)
async def confirm_password_reset(body: PasswordResetConfirmRequest) -> None: ...


@stub(
    router,
    "POST",
    "/auth/email-verification",
    status_code=204,
    response_model=None,
    dependencies=[Depends(public)],
    responses=e.error_responses(
        (400, e.invalid(e.field("token", "request.field_missing"))),
        (410, e.example(e.LINK_EXPIRED)),
    ),
)
async def verify_email(body: EmailVerificationRequest) -> None: ...


@stub(
    router,
    "POST",
    "/me/email-verification/resend",
    status_code=204,
    response_model=None,
    dependencies=[Depends(idempotent)],
    responses=e.error_responses(
        *[(401, item) for item in e.SIGNED_IN_401], (429, e.RATE_LIMITED_429)
    ),
)
async def resend_email_verification(caller: SignedIn) -> None: ...
