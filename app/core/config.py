from pathlib import Path
import os
from urllib.parse import parse_qsl, unquote, urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env", override=False)

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_URL_PARAMS = {"sslmode", "sslrootcert", "channel_binding"}
_SSLMODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
_CHANNEL_BINDING = {"disable", "prefer", "require"}


class ConfigurationError(ValueError):
    """Configuration errors must never contain setting values."""


def _parse_port(port: str, label: str) -> int:
    if not (port.isascii() and port.isdecimal() and len(port) <= 5
            and 1 <= int(port) <= 65535):
        raise ConfigurationError(f"{label} must be an integer from 1 to 65535")
    return int(port)


def _parse_database_url(url: str, label: str = "DATABASE_URL") -> dict[str, str | int]:
    """Parse a PostgreSQL URL without ever echoing any part of its value."""
    invalid = ConfigurationError(
        f"{label} must be a postgresql:// URL with user, password, host and database name"
    )
    try:
        parts = urlsplit(url)
        port = parts.port
        username = parts.username
        password = parts.password
    except ValueError:
        raise invalid from None

    if parts.scheme not in {"postgresql", "postgres"} or not parts.hostname:
        raise invalid
    if username is None or password is None or not parts.path.lstrip("/"):
        raise invalid

    user = unquote(username)
    secret = unquote(password)
    dbname = unquote(parts.path.lstrip("/"))
    if not user.strip() or not secret or not dbname.strip():
        raise invalid
    config: dict[str, str | int] = {
        "host": parts.hostname,
        "port": _parse_port(str(port), f"{label} port") if port is not None else 5432,
        "dbname": dbname,
        "user": user,
        "password": secret,
    }

    options: dict[str, str] = {}
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key not in _URL_PARAMS:
            raise ConfigurationError(f"{label} contains an unsupported parameter")
        options[key] = value
    if "sslmode" in options and options["sslmode"] not in _SSLMODES:
        raise ConfigurationError(f"{label} has an invalid sslmode")
    if "channel_binding" in options and options["channel_binding"] not in _CHANNEL_BINDING:
        raise ConfigurationError(f"{label} has an invalid channel_binding")
    if "sslrootcert" in options and not options["sslrootcert"].strip():
        raise ConfigurationError(f"{label} has an invalid sslrootcert")

    # Hosted databases require TLS. Local sockets/loopback keep PostgreSQL defaults
    # unless the URL sets sslmode explicitly.
    if "sslmode" not in options and parts.hostname.lower() not in _LOCAL_HOSTS:
        options["sslmode"] = "require"
    config.update(options)
    return config


def get_database_config() -> dict[str, str | int]:
    """DATABASE_URL takes precedence; DB_* remains the local fallback.

    Both forms are optional to switch: callers always receive the same
    keyword arguments for psycopg.connect, so no application logic changes.
    """
    database_url = os.getenv("DATABASE_URL", "").strip()
    if database_url:
        return _parse_database_url(database_url)

    keys = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")
    values = {key: os.getenv(key, "") for key in keys}
    missing = [key for key, value in values.items() if not value.strip()]
    if missing:
        raise ConfigurationError(f"Missing database settings: {', '.join(missing)}")

    port = _parse_port(values["DB_PORT"].strip(), "DB_PORT")
    config: dict[str, str | int] = {
        "host": values["DB_HOST"].strip(),
        "port": port,
        "dbname": values["DB_NAME"],
        "user": values["DB_USER"],
        "password": values["DB_PASSWORD"],
    }
    if config["host"].lower() not in _LOCAL_HOSTS:
        config["sslmode"] = "require"
    return config


def get_admin_database_config() -> dict[str, str | int]:
    """Configuration for read-only administrative verification only.

    Only TRADEX_ADMIN_DATABASE_URL is read. DATABASE_URL and DB_* are
    intentionally ignored so an administrative check never silently runs with
    the application's runtime credentials.
    """
    admin_url = os.getenv("TRADEX_ADMIN_DATABASE_URL", "").strip()
    if not admin_url:
        raise ConfigurationError(
            "TRADEX_ADMIN_DATABASE_URL must be set explicitly for administrative verification"
        )
    return _parse_database_url(admin_url, "TRADEX_ADMIN_DATABASE_URL")


def validate_trading_settings() -> None:
    enabled = os.getenv("LIVE_TRADING_ENABLED", "false").strip().lower()
    mode = os.getenv("TRADING_MODE", "PAPER").strip().upper()
    if enabled not in {"false", "0", "no", "off"} or mode != "PAPER":
        raise ConfigurationError("Only paper mode with live trading disabled is supported")


def get_cors_origins() -> list[str]:
    """Return explicit CORS allowed origins from CORS_ALLOWED_ORIGINS.

    Comma-separated list of origins (e.g. ``https://app.example.com,http://localhost:8000``).
    Empty by default so cross-origin browser access is opt-in and never wildcarded.
    """
    raw = os.getenv("CORS_ALLOWED_ORIGINS", "")
    origins: list[str] = []
    for item in raw.split(","):
        origin = item.strip().rstrip("/")
        if origin == "*":
            raise ConfigurationError("CORS_ALLOWED_ORIGINS must not contain wildcard '*'")
        if origin and origin not in origins:
            origins.append(origin)
    return origins
