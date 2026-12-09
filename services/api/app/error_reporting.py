"""Manual, categorical error telemetry: no exception or request data is accepted."""

import os
import re
from typing import Literal
from urllib.parse import urlsplit

import boto3  # type: ignore[import-untyped]
import sentry_sdk
import structlog
from botocore.config import Config  # type: ignore[import-untyped]
from sentry_sdk.types import Event, Hint

ErrorCode = Literal["API_UNAVAILABLE", "TELEMETRY_SELF_TEST"]
_CODES = frozenset({"API_UNAVAILABLE", "TELEMETRY_SELF_TEST"})
logger = structlog.get_logger()


def valid_dsn(value: object) -> bool:
    if not isinstance(value, str) or len(value) > 512:
        return False
    try:
        url = urlsplit(value)
        return bool(
            url.scheme == "https"
            and re.fullmatch(r"[0-9a-f]{32}", url.username or "")
            and re.fullmatch(
                r"o[0-9]+\.ingest(?:\.us)?\.sentry\.io", url.hostname or ""
            )
            and re.fullmatch(r"/[0-9]+", url.path)
            and url.password is None
            and url.port is None
            and not url.query
            and not url.fragment
        )
    except ValueError:
        return False


def scrub_event(event: Event, hint: Hint) -> Event | None:
    """Rebuild the packet; scopes, processors and caller context are untrusted."""
    if hint.get("attachments"):
        return None
    message = event.get("message")
    if not isinstance(message, str) or message not in _CODES:
        return None
    clean: Event = {"message": message, "level": "error", "platform": "python"}
    event_id = event.get("event_id")
    if isinstance(event_id, str) and re.fullmatch(r"[0-9a-f]{32}", event_id):
        clean["event_id"] = event_id
    environment = os.environ.get("VERIMED_ENV")
    if environment in {"dev", "demo", "prod", "test"}:
        clean["environment"] = environment
    release = os.environ.get("SENTRY_RELEASE", "")
    if re.fullmatch(r"[0-9a-f]{40}", release):
        clean["release"] = release
    return clean


def configure() -> bool:
    dsn = os.environ.get("SENTRY_DSN")
    secret_arn = os.environ.get("SENTRY_DSN_SECRET_ARN")
    if secret_arn:
        client = None
        try:
            client = boto3.client(
                "secretsmanager",
                config=Config(
                    connect_timeout=2, read_timeout=3, retries={"max_attempts": 0}
                ),
            )
            # Fetch once at cold start. Only the ARN appears in Lambda configuration.
            dsn = client.get_secret_value(SecretId=secret_arn)["SecretString"]
        except Exception:  # noqa: BLE001 -- never log SDK exceptions or secret responses.
            logger.error(
                "error_reporting_unavailable", reason="CONFIGURATION_UNAVAILABLE"
            )
            return False
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:  # noqa: BLE001 -- closing telemetry transport cannot break app startup.
                    logger.error(
                        "error_reporting_unavailable",
                        reason="CONFIGURATION_UNAVAILABLE",
                    )
    if not dsn:
        return False
    if not valid_dsn(dsn):
        logger.error("error_reporting_unavailable", reason="INVALID_CONFIGURATION")
        return False
    try:
        sentry_sdk.init(
            dsn=dsn,
            debug=False,
            default_integrations=False,
            auto_enabling_integrations=False,
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            max_breadcrumbs=0,
            traces_sample_rate=0.0,
            profiles_sample_rate=0.0,
            enable_logs=False,
            send_client_reports=False,
            before_send=scrub_event,
        )
    except Exception:  # noqa: BLE001 -- SDK configuration errors must not replace API responses.
        logger.error("error_reporting_unavailable", reason="INITIALIZATION_UNAVAILABLE")
        return False
    return True


def flush() -> None:
    """Flush before Lambda freezes; delivery acknowledgement still requires Sentry lookup."""
    if sentry_sdk.is_initialized():
        try:
            sentry_sdk.flush(timeout=2)
        except Exception:  # noqa: BLE001 -- telemetry must not alter clinical responses.
            logger.error("error_reporting_unavailable", reason="FLUSH_UNAVAILABLE")


def report(code: ErrorCode) -> str | None:
    """Return an SDK event ID, which is not a remote-delivery acknowledgement."""
    if code not in _CODES:
        return None
    # An empty IaC-created destination may be populated after this process starts.
    if not sentry_sdk.is_initialized() and not configure():
        return None
    try:
        return sentry_sdk.capture_message(code, level="error")
    except Exception:  # noqa: BLE001 -- telemetry cannot replace the API failure response
        # An unavailable telemetry destination must not replace the API response.
        return None
