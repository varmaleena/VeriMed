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
