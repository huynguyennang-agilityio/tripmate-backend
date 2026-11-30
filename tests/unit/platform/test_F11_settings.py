"""F11 (code agent's own tests): APP_ENV, the four production settings, and the pool size.

EPIC-11 spec, section 2.7: with `APP_ENV=production` the Sentry DSN, the OTLP endpoint and
headers, and the access token public keys are required. A message names the setting and never a
value.
"""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app.platform.config import (
    DEFAULT_DATABASE_MAX_OVERFLOW,
    DEFAULT_DATABASE_POOL_SIZE,
    PRODUCTION_REQUIRED,
    SETTING_NAMES,
    SettingsError,
    load_settings,
)

BASE = {
    "DATABASE_URL": "postgresql+asyncpg://tripmate:pw@127.0.0.1:5432/tripmate",
    "REDIS_URL": "redis://127.0.0.1:6379/0",
    "RELEASE_VERSION": "1.0.0",
}
SECRET = "f11-secret-value"  # noqa: S105 (a made-up value)
KEY = (
    Ed25519PrivateKey.generate()
    .public_key()
    .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    .decode()
)
PRODUCTION = {
    **BASE,
    "APP_ENV": "production",
    "SENTRY_DSN": "https://abc@o1.ingest.sentry.io/1",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "https://otlp.example.net/otlp",
    "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Basic%20abc",
    "ACCESS_TOKEN_PUBLIC_KEYS": KEY,
}


def test_F11_app_env_is_local_by_default_and_the_four_settings_stay_optional() -> None:
    settings = load_settings(BASE)
    assert settings.app_env == "local"
    assert settings.sentry_dsn is None
    assert settings.access_token_public_keys == ()


def test_F11_app_env_local_given_is_accepted() -> None:
    assert load_settings({**BASE, "APP_ENV": "local"}).app_env == "local"


def test_F11_production_with_the_four_settings_is_accepted() -> None:
    assert load_settings(PRODUCTION).app_env == "production"


@pytest.mark.parametrize("name", PRODUCTION_REQUIRED)
def test_F11_production_without_one_of_the_four_names_it(name: str) -> None:
    environ = {k: v for k, v in PRODUCTION.items() if k != name}
    with pytest.raises(SettingsError) as raised:
        load_settings(environ)
    assert raised.value.problems == [f"{name} is missing (APP_ENV=production)"]


def test_F11_production_with_an_empty_value_counts_as_missing_and_names_every_missing_one() -> None:
    environ = {**BASE, "APP_ENV": "production", "SENTRY_DSN": ""}
    with pytest.raises(SettingsError) as raised:
        load_settings(environ)
    message = str(raised.value)
    for name in PRODUCTION_REQUIRED:
        assert name in message


def test_F11_production_never_prints_a_value() -> None:
    environ = {**PRODUCTION, "SENTRY_DSN": SECRET}
    del environ["OTEL_EXPORTER_OTLP_ENDPOINT"]
    with pytest.raises(SettingsError) as raised:
        load_settings(environ)
    assert SECRET not in str(raised.value)
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" in str(raised.value)
    assert "SENTRY_DSN" in str(raised.value)  # the given value is wrong, named by its setting


@pytest.mark.parametrize("value", [SECRET, "Production", "staging"])
def test_F11_any_other_app_env_stops_start_up_naming_the_setting(value: str) -> None:
    with pytest.raises(SettingsError) as raised:
        load_settings({**BASE, "APP_ENV": value})
    assert "APP_ENV" in str(raised.value)
    assert value not in str(raised.value)


def test_F11_pool_settings_default_and_are_read() -> None:
    settings = load_settings(BASE)
    assert settings.database_pool_size == DEFAULT_DATABASE_POOL_SIZE == 5
    assert settings.database_max_overflow == DEFAULT_DATABASE_MAX_OVERFLOW == 10
    settings = load_settings({**BASE, "DATABASE_POOL_SIZE": "3", "DATABASE_MAX_OVERFLOW": "0"})
    assert (settings.database_pool_size, settings.database_max_overflow) == (3, 0)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DATABASE_POOL_SIZE", "0"),
        ("DATABASE_POOL_SIZE", "abc"),
        ("DATABASE_MAX_OVERFLOW", "-1"),
        ("DATABASE_MAX_OVERFLOW", SECRET),
    ],
)
def test_F11_a_bad_pool_setting_names_the_setting_and_not_the_value(name: str, value: str) -> None:
    with pytest.raises(SettingsError) as raised:
        load_settings({**BASE, name: value})
    assert name in str(raised.value)
    assert value not in str(raised.value)


def test_F11_every_new_setting_is_in_env_example_and_in_render_yaml() -> None:
    from tests.support import REPO_ROOT

    example = (REPO_ROOT / ".env.example").read_text()
    render = (REPO_ROOT / "render.yaml").read_text()
    for name in SETTING_NAMES:
        assert f"\n{name}=" in example, name
    for name in ("APP_ENV", "DATABASE_POOL_SIZE", "DATABASE_MAX_OVERFLOW", *PRODUCTION_REQUIRED):
        assert f"key: {name}\n" in render, name


def test_F11_the_engine_uses_the_pool_settings() -> None:
    from app.platform.db import create_engine

    engine = create_engine(BASE["DATABASE_URL"], pool_size=3, max_overflow=2)
    pool = engine.sync_engine.pool
    assert (pool.size(), pool._max_overflow) == (3, 2)  # type: ignore[attr-defined]
