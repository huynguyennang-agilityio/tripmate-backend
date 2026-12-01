"""B0 Accounts contract stub, level A: cases B0-1 and B0-3 (EPIC-01 spec 4.2, 5.1).

The app runs in process on the real PostgreSQL (at the head migration) and Redis, with the
general ceiling off, as in F7: the endpoints that require an `Idempotency-Key` use the
platform's idempotency keys. Each endpoint is called as its access declaration of spec 4.2
allows: a public one with no token, one that needs an access token with a valid token (an
Ed25519 key pair made by the test, as in F5) and a session hook, set by the test on the built
app, that says every session is active. The body sent is one the operation's request schema in
the app's own contract accepts (`b0_support.request_body`). Each test is named with the
requirement ID it proves and the case ID. The interface is in tests/INTERFACE.md, section
"B0: Accounts contract stub".
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.api.platform.f6_support import token_for
from tests.contract.identity.b0_support import (
    ENDPOINTS,
    ERROR_KEYS,
    IDEMPOTENCY_KEY,
    KEY_REQUIRED,
    NOT_IMPLEMENTED,
    NOT_SIGNED_IN,
    REQUEST_INVALID,
    SIGNED_IN,
    Endpoint,
    endpoints,
    operation,
    request_body,
)
from tests.integration.platform.f7_support import migrate, use_services
from tests.support import build_app, client_for

DEVICE_HEADER = "X-Device-Id"


@pytest.fixture(scope="module", autouse=True)
def migrated_database() -> None:
    migrate()


@pytest.fixture
def signing_key(set_settings, monkeypatch: pytest.MonkeyPatch) -> Any:
    return use_services(set_settings, monkeypatch)


async def _every_session_is_active(session_id: uuid.UUID) -> bool:
    return True


def _app() -> Any:
    app = build_app()
    # The test's own answer to "is this session active?", in place of whatever is registered.
    app.state.registry.session_hook = _every_session_is_active
    return app


def _error_code(response: Any) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict) or set(body) != {"error"} or set(body["error"]) != ERROR_KEYS:
        return None
    return str(body["error"]["code"])


def _headers(endpoint: Endpoint, token: str | None) -> dict[str, str]:
    headers = {DEVICE_HEADER: str(uuid.uuid4())}
    if endpoint.key == KEY_REQUIRED:
        headers[IDEMPOTENCY_KEY] = str(uuid.uuid4())
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _call(
    client: Any,
    contract: dict[str, Any],
    endpoint: Endpoint,
    token: str | None,
    *,
    extra: dict[str, Any] | None = None,
) -> Any:
    op = operation(contract, endpoint)
    assert op is not None, f"{endpoint.name} is not in the app's contract"
    body = request_body(contract, op, endpoint.name)
    if extra is not None:
        body = {**(body or {}), **extra}
    kwargs: dict[str, Any] = {"headers": _headers(endpoint, token)}
    if body is not None:
        kwargs["json"] = body
    return await client.request(endpoint.method, endpoint.url(str(uuid.uuid4())), **kwargs)


async def _assert_stubs_answer_501(requirement: str, signing_key: Any) -> None:
    app = _app()
    contract = app.openapi()
    chosen = endpoints(requirement=requirement)
    assert chosen, requirement
    problems = []
    async with client_for(app) as client:
        for endpoint in chosen:
            token = (
                token_for(signing_key, str(uuid.uuid4())) if endpoint.access == SIGNED_IN else None
            )
            if operation(contract, endpoint) is None:
                problems.append(f"{endpoint.name}: not in the app's contract")
                continue
            response = await _call(client, contract, endpoint, token)
            code = _error_code(response)
            if response.status_code != 501 or code != NOT_IMPLEMENTED:
                problems.append(f"{endpoint.name}: {response.status_code} {response.text}")
    assert problems == [], "\n".join(problems)


# -- B0-1 (A) ------------------------------------------------------------------------------


async def test_AUTH_01_B0_1_register_and_sign_in_stubs_answer_501(signing_key) -> None:
    await _assert_stubs_answer_501("AUTH-01", signing_key)


async def test_AUTH_02_B0_1_session_stubs_answer_501(signing_key) -> None:
    await _assert_stubs_answer_501("AUTH-02", signing_key)


async def test_AUTH_03_B0_1_profile_stubs_answer_501(signing_key) -> None:
    await _assert_stubs_answer_501("AUTH-03", signing_key)


async def test_AUTH_06_B0_1_password_reset_stubs_answer_501(signing_key) -> None:
    await _assert_stubs_answer_501("AUTH-06", signing_key)


async def test_AUTH_07_B0_1_email_verification_stubs_answer_501(signing_key) -> None:
    await _assert_stubs_answer_501("AUTH-07", signing_key)


async def test_AUTH_01_B0_1_a_stub_that_requires_a_key_refuses_a_call_without_one(
    signing_key,
) -> None:
    # Spec 4.2, "Required": a call with no Idempotency-Key is `400
    # request.idempotency_key_required` (EPIC-11 spec, section 2.4), not `501`.
    app = _app()
    contract = app.openapi()
    problems = []
    async with client_for(app) as client:
        for endpoint in [e for e in ENDPOINTS if e.key == KEY_REQUIRED]:
            if operation(contract, endpoint) is None:
                problems.append(f"{endpoint.name}: not in the app's contract")
                continue
            token = (
                token_for(signing_key, str(uuid.uuid4())) if endpoint.access == SIGNED_IN else None
            )
            op = operation(contract, endpoint)
            assert op is not None
            body = request_body(contract, op, endpoint.name)
            headers = _headers(endpoint, token)
            del headers[IDEMPOTENCY_KEY]
            response = await client.request(
                endpoint.method, endpoint.url(str(uuid.uuid4())), headers=headers, json=body
            )
            code = _error_code(response)
            if (response.status_code, code) != (400, "request.idempotency_key_required"):
                problems.append(f"{endpoint.name}: {response.status_code} {response.text}")
    assert problems == [], "\n".join(problems)


async def test_AUTH_03_B0_extra_patch_me_with_an_email_is_refused(signing_key) -> None:
    # Spec 5.1: `PATCH /v1/me` takes the display name only; a body with `email` is `400
    # request.invalid`. Control: the same body without `email` reaches the stub.
    patch_me = next(e for e in ENDPOINTS if e.name == "PATCH /v1/me")
    app = _app()
    contract = app.openapi()
    async with client_for(app) as client:
        token = token_for(signing_key, str(uuid.uuid4()))
        control = await _call(client, contract, patch_me, token)
        refused = await _call(
            client, contract, patch_me, token, extra={"email": "b0-probe@example.com"}
        )

    assert (control.status_code, _error_code(control)) == (501, NOT_IMPLEMENTED), control.text
    assert (refused.status_code, _error_code(refused)) == (400, REQUEST_INVALID), refused.text


# -- B0-3 ----------------------------------------------------------------------------------


async def test_FR_01_B0_3_signed_in_stubs_called_with_no_token_answer_401_not_signed_in(
    signing_key,
) -> None:
    app = _app()
    contract = app.openapi()
    chosen = endpoints(access=SIGNED_IN)
    problems = []
    async with client_for(app) as client:
        for endpoint in chosen:
            if operation(contract, endpoint) is None:
                problems.append(f"{endpoint.name}: not in the app's contract")
                continue
            response = await _call(client, contract, endpoint, None)
            code = _error_code(response)
            if (response.status_code, code) != (401, NOT_SIGNED_IN):
                problems.append(f"{endpoint.name}: {response.status_code} {response.text}")
    assert problems == [], "\n".join(problems)
