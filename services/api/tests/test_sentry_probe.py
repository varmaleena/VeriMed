import json

import pytest
import sentry_destination
from sentry_probe import privacy_shape


def test_received_event_requires_no_identifiers_or_request_interfaces() -> None:
    assert all(privacy_shape({"message": "TELEMETRY_SELF_TEST"}).values())
    assert not all(
        privacy_shape(
            {
                "message": "TELEMETRY_SELF_TEST",
                "entries": [{"type": "request"}],
                "user": {"email": "unit@example.invalid"},
            }
        ).values()
    )


def test_project_privacy_update_is_scoped_and_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def cli(arguments: list[str]) -> dict[str, object]:
        if len(arguments) == 2:
            return {"relayPiiConfig": None}
        assert arguments[:4] == ["api", "projects/unit/api/", "-X", "PUT"]
        policy = json.loads(arguments[-1])["relayPiiConfig"]
        return {
            "dataScrubber": True,
            "dataScrubberDefaults": True,
            "scrubIPAddresses": True,
            "scrapeJavaScript": False,
            "relayPiiConfig": policy,
        }

    monkeypatch.setattr(sentry_destination, "cli_json", cli)
    sentry_destination.configure_project_privacy("unit/api")
    monkeypatch.setattr(sentry_destination, "cli_json", lambda arguments: {})
    with pytest.raises(ValueError, match="PROJECT_PRIVACY_UNCONFIRMED"):
        sentry_destination.configure_project_privacy("unit/api")


def test_receiver_accepts_only_null_geo_and_opaque_trace_ids() -> None:
    event = {
        "message": "TELEMETRY_SELF_TEST",
        "user": {"geo": {"country_code": None}},
        "contexts": {
            "trace": {
                "trace_id": "a" * 32,
                "span_id": "b" * 16,
                "status": "unknown",
                "type": "trace",
            }
        },
    }
    assert all(privacy_shape(event).values())
    event["user"] = {"geo": {"city": "unit-private-marker"}}
    assert not all(privacy_shape(event).values())


def test_browser_receipt_requires_the_exact_categorical_message() -> None:
    assert all(
        privacy_shape(
            {"message": "BROWSER_RUNTIME_UNAVAILABLE"}, "BROWSER_RUNTIME_UNAVAILABLE"
        ).values()
    )
    assert not all(
        privacy_shape(
            {"message": "unit-private-marker"}, "BROWSER_RUNTIME_UNAVAILABLE"
        ).values()
    )
