"""Prove the actual SDK envelope excludes sensitive scope and exception data."""

import json
from typing import Any

import boto3  # type: ignore[import-untyped]
import pytest
import sentry_sdk
from app import error_reporting, main
from app.error_reporting import report, scrub_event
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport


def test_scrubber_rebuilds_and_drops_unknown_events() -> None:
    assert scrub_event({"message": "patient secret"}, {}) is None
    assert (
        scrub_event({"message": "API_UNAVAILABLE"}, {"attachments": [object()]}) is None
    )


@pytest.mark.parametrize(
    "value",
    [
        "https://" + "a" * 32 + "@o1.ingest.us.sentry.io/1",
        "https://" + "b" * 32 + "@o1.ingest.sentry.io/1",
    ],
)
def test_only_hosted_us_dsn_is_valid(value: str) -> None:
    assert error_reporting.valid_dsn(value)


@pytest.mark.parametrize(
    "value",
    [
        None,
        "http://key@localhost/1",
        "https://" + "a" * 32 + "@evil.invalid/1",
        "https://" + "a" * 32 + ":password@o1.ingest.us.sentry.io/1",
        "https://" + "a" * 32 + "@o1.ingest.us.sentry.io:443/1",
        "https://" + "a" * 32 + "@o1.ingest.us.sentry.io/1?private=value",
        "https://" + "a" * 32 + "@o1.ingest.us.sentry.io/1#private",
        "https://" + "a" * 32 + "@o1.ingest.us.sentry.io:invalid/1",
    ],
)
def test_dsn_rejects_untrusted_destinations(value: object) -> None:
    assert not error_reporting.valid_dsn(value)


def test_configuration_failure_does_not_leak_or_replace_api(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Secret:
        def get_secret_value(self, **kwargs: object) -> Any:
            raise RuntimeError("sensitive-marker")

        def close(self) -> None:
            pass

    monkeypatch.setenv("SENTRY_DSN_SECRET_ARN", "unit-secret-arn")
    monkeypatch.setenv(
        "SENTRY_DSN", "https://" + "a" * 32 + "@o1.ingest.us.sentry.io/1"
    )
    monkeypatch.setattr(boto3, "client", lambda *a, **kw: Secret())
    assert not error_reporting.configure()  # Never fall back to another destination.
    assert "sensitive-marker" not in capsys.readouterr().out


def test_secret_configuration_disables_automatic_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, Any] = {}
    closed: list[bool] = []

    class Secret:
        def get_secret_value(self, **kwargs: object) -> dict[str, str]:
            assert kwargs == {"SecretId": "unit-secret-arn"}
            return {"SecretString": "https://" + "a" * 32 + "@o1.ingest.us.sentry.io/1"}

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setenv("SENTRY_DSN_SECRET_ARN", "unit-secret-arn")
    monkeypatch.setenv("SENTRY_DEBUG", "true")
    monkeypatch.setattr(boto3, "client", lambda *a, **kw: Secret())
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: observed.update(kwargs))
    assert error_reporting.configure() and closed == [True]
    for option in (
        "debug",
        "default_integrations",
        "auto_enabling_integrations",
        "send_default_pii",
        "enable_logs",
        "send_client_reports",
    ):
        assert observed[option] is False
    assert observed["traces_sample_rate"] == observed["profiles_sample_rate"] == 0
    assert observed["before_send"] is scrub_event


def test_release_metadata_comes_only_from_validated_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SENTRY_RELEASE", "a" * 40)
    monkeypatch.setenv("VERIMED_ENV", "dev")
    event = scrub_event(
        {
            "message": "API_UNAVAILABLE",
            "release": "sensitive-marker",
            "environment": "sensitive-marker",
        },
        {},
    )
    assert (
        event is not None
        and event["release"] == "a" * 40
        and event["environment"] == "dev"
    )
    monkeypatch.setenv("SENTRY_RELEASE", "sensitive-marker")
    monkeypatch.setenv("VERIMED_ENV", "sensitive-marker")
    assert scrub_event({"message": "API_UNAVAILABLE"}, {}) == {
        "message": "API_UNAVAILABLE",
        "level": "error",
        "platform": "python",
    }


def test_self_test_requires_exact_private_event_and_flushes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def record(code: str) -> str:
        calls.append(code)
        return "a" * 32

    monkeypatch.setattr(main, "report", record)
    monkeypatch.setattr(main, "flush_error_reporting", lambda: calls.append("flush"))
    monkeypatch.setenv("VERIMED_TRACE_EXPORTER", "console")
    assert main.handler({"source": "verimed.telemetry.self-test"}, None) == {
        "status": "EMITTED",
        "event_id": "a" * 32,
    }
    assert calls == ["TELEMETRY_SELF_TEST", "flush"]
    calls.clear()
    monkeypatch.setattr(main, "_gateway", lambda event, context: {"statusCode": 404})
    assert main.handler(
        {"source": "verimed.telemetry.self-test", "requestContext": {}}, None
    ) == {"statusCode": 404}
    assert calls == ["flush"]
    assert scrub_event(
        {"message": "API_UNAVAILABLE", "extra": {"note": "private"}}, {}
    ) == {"message": "API_UNAVAILABLE", "level": "error", "platform": "python"}


def test_actual_sdk_envelope_has_no_scope_data() -> None:
    packets: list[bytes] = []

    class RecordingTransport(Transport):
        def capture_envelope(self, envelope: Envelope) -> None:
            packets.append(envelope.serialize())

    with (
        sentry_sdk.init(
            dsn="https://public@example.invalid/1",
            transport=RecordingTransport,
            default_integrations=False,
            auto_enabling_integrations=False,
            send_client_reports=False,
            before_send=scrub_event,
        ),
        sentry_sdk.isolation_scope() as scope,
    ):
        scope.set_user({"email": "sensitive-marker@example.invalid"})
        scope.set_extra("clinical_note", "sensitive-marker")
        scope.set_context("request", {"authorization": "sensitive-marker"})
        scope.add_breadcrumb(message="sensitive-marker")
        assert report("TELEMETRY_SELF_TEST") is not None
        sentry_sdk.capture_exception(ValueError("sensitive-marker"))
    assert len(packets) == 1
    assert b"sensitive-marker" not in packets[0]
    event = json.loads(packets[0].splitlines()[-1])
    assert event["message"] == "TELEMETRY_SELF_TEST"
    assert (
        not {"user", "extra", "contexts", "breadcrumbs", "exception", "request"}
        & event.keys()
    )
