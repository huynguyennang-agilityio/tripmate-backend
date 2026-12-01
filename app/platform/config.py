"""Settings: read from environment variables once at start-up, and checked.

No `.env` file is read. An error names the setting and never prints a value,
because values hold passwords (EPIC-11 spec, section 2.7).
"""

from __future__ import annotations

import os
import re
import sys
from typing import Annotated, Any, Literal
from urllib.parse import unquote, urlsplit

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    ValidationError,
    field_validator,
)
from redis import ConnectionPool
from sentry_sdk.utils import BadDsn, Dsn
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

# Setting name -> field name. Every name is listed in `.env.example`.
SETTING_NAMES = {
    "DATABASE_URL": "database_url",
    "REDIS_URL": "redis_url",
    "RELEASE_VERSION": "release_version",
    "PORT": "port",
    "ACCESS_TOKEN_PUBLIC_KEYS": "access_token_public_keys",
    "RATE_LIMIT_PER_MINUTE": "rate_limit_per_minute",
    "SENTRY_DSN": "sentry_dsn",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "otel_exporter_otlp_endpoint",
    "OTEL_EXPORTER_OTLP_HEADERS": "otel_exporter_otlp_headers",
    "APP_ENV": "app_env",
    "DATABASE_POOL_SIZE": "database_pool_size",
    "DATABASE_MAX_OVERFLOW": "database_max_overflow",
    "CORS_ORIGINS": "cors_origins",
}

# `APP_ENV=production` makes these four required (EPIC-11 spec, section 2.7); locally and in
# tests they stay optional.
PRODUCTION_REQUIRED = (
    "SENTRY_DSN",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_HEADERS",
    "ACCESS_TOKEN_PUBLIC_KEYS",
)

DEFAULT_PORT = 8000
DEFAULT_RATE_LIMIT_PER_MINUTE = 300
# Connections one process keeps open, and may open on top of those under load. Each process
# (API, worker, scheduler) has its own pool: 5 + 10 each is far above Supabase's free session
# pooler (about 15 clients for the three processes), so `render.yaml` sets 3 and 2.
DEFAULT_DATABASE_POOL_SIZE = 5
DEFAULT_DATABASE_MAX_OVERFLOW = 10

# The SSL modes asyncpg takes in its `ssl` parameter, named as libpq's `sslmode`.
SSL_MODES = frozenset({"disable", "allow", "prefer", "require", "verify-ca", "verify-full"})


class SettingsError(Exception):
    """The settings are missing or wrong. The message names settings, never values."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("Settings are not valid: " + "; ".join(problems))


def _checked_database_url(secret: SecretStr) -> SecretStr:
    # Every message here is fixed text: a parser's own message can quote the value.
    try:
        url = make_url(secret.get_secret_value())
    except (ArgumentError, ValueError):
        raise ValueError("not a valid database address") from None
    # Render gives `postgresql://`; the app always talks to it through asyncpg.
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+asyncpg")
    if url.drivername != "postgresql+asyncpg":
        raise ValueError("must be a postgresql+asyncpg:// address")
    # asyncpg takes no libpq parameter: libpq's `sslmode` becomes asyncpg's `ssl`,
    # and any other parameter would fail only at the first connection.
    query = dict(url.query)
    if "sslmode" in query:
        if "ssl" in query:
            raise ValueError("takes ssl or sslmode, not both")
        query["ssl"] = query.pop("sslmode")
    if set(query) - {"ssl"}:
        raise ValueError("takes no query parameter other than ssl or sslmode")
    if "ssl" in query and query["ssl"] not in SSL_MODES:
        raise ValueError("ssl or sslmode must be one of " + ", ".join(sorted(SSL_MODES)))
    url = url.set(query=query)
    return SecretStr(url.render_as_string(hide_password=False))


def _checked_redis_url(secret: SecretStr) -> SecretStr:
    value = secret.get_secret_value()
    if not value.startswith(("redis://", "rediss://")):
        raise ValueError("must be a redis:// or rediss:// address")
    try:
        ConnectionPool.from_url(value)  # parses only; nothing connects
    except ValueError:
        raise ValueError("not a valid Redis address") from None
    # redis-py ignores a database number it cannot read, so check it here.
    database = urlsplit(value).path.removeprefix("/")
    if database and not (database.isascii() and database.isdigit()):
        raise ValueError("the database after the last / must be a whole number")
    return secret


def _checked_sentry_dsn(secret: SecretStr) -> SecretStr:
    try:
        Dsn(secret.get_secret_value())
    except (BadDsn, ValueError):
        raise ValueError("not a valid Sentry DSN") from None
    return secret


def _checked_otlp_endpoint(value: str) -> str:
    try:
        parts = urlsplit(value)
        port = parts.port  # raises ValueError for a port that is not a number
    except ValueError:
        raise ValueError("not a valid address") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("must be an http:// or https:// address")
    if port is not None and port == 0:
        raise ValueError("not a valid address")
    if parts.query or parts.fragment:
        raise ValueError("takes no query or fragment")
    return value


def parse_otlp_headers(value: str) -> dict[str, str]:
    """`key=value` pairs separated by `,`, values URL-encoded (the OpenTelemetry format).

    Raises ValueError with fixed text: the message never quotes the value.
    """
    headers: dict[str, str] = {}
    for pair in value.split(","):
        if not pair.strip():
            continue
        key, separator, raw = pair.partition("=")
        key = key.strip()
        if not separator or not key or not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("must be key=value pairs separated by commas")
        decoded = unquote(raw.strip())
        if any(not char.isprintable() for char in decoded):
            raise ValueError("a value holds a control character")
        headers[key] = decoded
    if not headers:
        raise ValueError("must be key=value pairs separated by commas")
    return headers


# `scheme://host` with an optional `:port`: no user, path (a trailing `/` is one), query, or `*`.
# Lower case only, and no default port: a browser sends `Origin` in lower case and leaves the
# default port out, and Starlette compares the strings exactly, so anything else would start
# fine and never match.
_ORIGIN = re.compile(r"[a-z][a-z0-9+.\-]*://(?:[a-z0-9.\-]+|\[[0-9a-f:.]+\])(?::[0-9]{1,5})?")
_DEFAULT_PORT_SUFFIX = {"http": ":80", "https": ":443"}


def _is_origin(entry: str) -> bool:
    if _ORIGIN.fullmatch(entry) is None:
        return False
    scheme = entry.partition("://")[0]
    suffix = _DEFAULT_PORT_SUFFIX.get(scheme)
    return suffix is None or not entry.endswith(suffix)


def _checked_origins(value: Any) -> tuple[str, ...]:
    """Origins separated by `,`; spaces around entries and empty entries are ignored."""
    if not isinstance(value, str):
        raise ValueError("must be text")
    origins = tuple(entry.strip() for entry in value.split(",") if entry.strip())
    # The message is fixed text: it never quotes the entry.
    if not all(_is_origin(origin) for origin in origins):
        raise ValueError(
            "each entry must be a lower-case origin: scheme://host with an optional :port that"
            " is not the scheme's default"
        )
    return origins


_PEM_BLOCK = re.compile(r"-----BEGIN PUBLIC KEY-----.*?-----END PUBLIC KEY-----", re.DOTALL)


def _checked_public_keys(value: Any) -> tuple[str, ...]:
    """One or more Ed25519 public keys in PEM, one after another; each is returned as one PEM."""
    if not isinstance(value, str):
        raise ValueError("must be text")
    blocks = _PEM_BLOCK.findall(value)
    # Whatever lies between the blocks must be blank, so a damaged block is not skipped.
    if not blocks or _PEM_BLOCK.sub("", value).strip():
        raise ValueError("must hold only PEM public keys (BEGIN PUBLIC KEY)")
    for block in blocks:
        try:
            key = load_pem_public_key(block.encode("ascii", errors="replace"))
        except (ValueError, UnsupportedAlgorithm):
            raise ValueError("holds a public key that cannot be read") from None
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("holds a public key that is not an Ed25519 key")
    return tuple(blocks)


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Both addresses can hold a password: `SecretStr` keeps them out of `repr()`
    # and logs. They are unwrapped only where the engine and the Redis client are made.
    database_url: Annotated[SecretStr, Field(min_length=1)]
    redis_url: Annotated[SecretStr, Field(min_length=1)]
    release_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    port: Annotated[int, Field(ge=1, le=65535)] = DEFAULT_PORT
    # Public keys, not secrets. Optional: without one, every route that is not public
    # answers `401 auth.not_signed_in` (EPIC-11 spec, section 2.2).
    access_token_public_keys: tuple[str, ...] = ()
    # The general ceiling: requests a minute for an IP address and a user. 0 turns it off.
    rate_limit_per_minute: Annotated[int, Field(ge=0)] = DEFAULT_RATE_LIMIT_PER_MINUTE
    # Error reporting and telemetry (EPIC-11 spec, section 2.6). All three are optional: without
    # `sentry_dsn` nothing goes to Sentry; without the endpoint no trace or metric leaves the
    # process. A DSN and the headers are secrets, so `SecretStr` keeps them out of `repr()`.
    sentry_dsn: SecretStr | None = None
    otel_exporter_otlp_endpoint: str | None = None
    otel_exporter_otlp_headers: SecretStr | None = None
    # `local` (default) or `production`; `production` requires the four settings of
    # `PRODUCTION_REQUIRED`, which `load_settings` checks (EPIC-11 spec, section 2.7).
    app_env: Literal["local", "production"] = "local"
    # The size of each process's connection pool (see DEFAULT_DATABASE_POOL_SIZE).
    database_pool_size: Annotated[int, Field(ge=1)] = DEFAULT_DATABASE_POOL_SIZE
    database_max_overflow: Annotated[int, Field(ge=0)] = DEFAULT_DATABASE_MAX_OVERFLOW
    # The origins a browser may call the API from (EPIC-11 spec, section 2.11). Empty: none.
    cors_origins: tuple[str, ...] = ()

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _origins(cls, value: Any) -> tuple[str, ...]:
        return _checked_origins(value)

    @field_validator("access_token_public_keys", mode="before")
    @classmethod
    def _ed25519_public_keys(cls, value: Any) -> tuple[str, ...]:
        return _checked_public_keys(value)

    @field_validator("database_url")
    @classmethod
    def _postgresql_with_asyncpg(cls, secret: SecretStr) -> SecretStr:
        return _checked_database_url(secret)

    @field_validator("sentry_dsn")
    @classmethod
    def _sentry_dsn(cls, secret: SecretStr | None) -> SecretStr | None:
        return None if secret is None else _checked_sentry_dsn(secret)

    @field_validator("otel_exporter_otlp_endpoint")
    @classmethod
    def _otlp_endpoint(cls, value: str | None) -> str | None:
        return None if value is None else _checked_otlp_endpoint(value)

    @field_validator("otel_exporter_otlp_headers")
    @classmethod
    def _otlp_headers(cls, secret: SecretStr | None) -> SecretStr | None:
        if secret is not None:
            parse_otlp_headers(secret.get_secret_value())
        return secret

    @field_validator("redis_url")
    @classmethod
    def _redis(cls, secret: SecretStr) -> SecretStr:
        return _checked_redis_url(secret)


class DatabaseSettings(BaseModel):
    """Only the database address, for what needs no other setting (Alembic)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    database_url: Annotated[SecretStr, Field(min_length=1)]

    @field_validator("database_url")
    @classmethod
    def _postgresql_with_asyncpg(cls, secret: SecretStr) -> SecretStr:
        return _checked_database_url(secret)


def _problem(error: Any) -> str:
    field = str(error["loc"][0]) if error["loc"] else ""
    name = next((n for n, f in SETTING_NAMES.items() if f == field), field)
    if error["type"] == "missing":
        return f"{name} is missing"
    # `msg` describes the rule that failed; the value is in `input`, which is never shown.
    return f"{name} is not valid: {error['msg']}"


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    """Read and check the settings. Raises SettingsError naming each wrong setting."""
    source = os.environ if environ is None else environ
    values = {field: source[name] for name, field in SETTING_NAMES.items() if source.get(name)}
    problems: list[str] = []
    settings: Settings | None = None
    try:
        settings = Settings.model_validate(values)
    except ValidationError as error:
        problems = [_problem(e) for e in error.errors(include_input=False)]
    if values.get("app_env") == "production":
        # By name only, together with every other problem.
        problems += [
            f"{name} is missing (APP_ENV=production)"
            for name in PRODUCTION_REQUIRED
            if not source.get(name)
        ]
    if problems or settings is None:
        raise SettingsError(problems)
    return settings


def load_settings_or_exit() -> Settings:
    """For a process entry point: the settings, or exit with code 2 naming what is wrong."""
    try:
        return load_settings()
    except SettingsError as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2) from None


def load_database_url_or_exit() -> str:
    """For a process that needs only the database (Alembic): its checked address, or exit 2.

    Reads and checks `DATABASE_URL` as `load_settings` does, and no other setting.
    The message names the setting and never its value.
    """
    value = os.environ.get("DATABASE_URL")
    try:
        return DatabaseSettings.model_validate(
            {"database_url": value} if value else {}
        ).database_url.get_secret_value()
    except ValidationError as error:
        problems = [_problem(e) for e in error.errors(include_input=False)]
        print(str(SettingsError(problems)), file=sys.stderr)
        raise SystemExit(2) from None
