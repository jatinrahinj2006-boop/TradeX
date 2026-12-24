from pathlib import Path
import os

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env", override=False)


class ConfigurationError(ValueError):
    """Configuration errors must never contain setting values."""


def get_database_config() -> dict[str, str | int]:
    keys = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")
    values = {key: os.getenv(key, "") for key in keys}
    missing = [key for key, value in values.items() if not value.strip()]
    if missing:
        raise ConfigurationError(f"Missing database settings: {', '.join(missing)}")

    port = values["DB_PORT"].strip()
    if not (port.isascii() and port.isdecimal() and len(port) <= 5
            and 1 <= int(port) <= 65535):
        raise ConfigurationError("DB_PORT must be an integer from 1 to 65535")

    return {
        "host": values["DB_HOST"].strip(),
        "port": int(port),
        "dbname": values["DB_NAME"],
        "user": values["DB_USER"],
        "password": values["DB_PASSWORD"],
    }


def validate_trading_settings() -> None:
    enabled = os.getenv("LIVE_TRADING_ENABLED", "false").strip().lower()
    mode = os.getenv("TRADING_MODE", "PAPER").strip().upper()
    if enabled not in {"false", "0", "no", "off"} or mode != "PAPER":
        raise ConfigurationError("Only paper mode with live trading disabled is supported")
