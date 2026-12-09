"""Verify a real browser SDK packet, authenticated tunnel and exact scrubbed remote receipt."""

import json
import re
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from botocore.config import Config  # type: ignore[import-untyped]
from sentry_destination import cli_json, target
from sentry_probe import privacy_shape
from trace_probe import inspect_span_names


def verify_browser_reporting(
    page: Any, destination: str, session: Any, origin: str, forbidden: list[str]
) -> dict[str, Any]:
    destination = target(destination)
    report: dict[str, Any] = {
        "status": "FAIL",
        "target": destination,
        "verified_at": datetime.now(UTC).isoformat(),
    }
    captured: dict[str, Any] = {}
    trace_id = secrets.token_hex(16)
    traceparent = "00-" + trace_id + "-" + secrets.token_hex(8) + "-01"
    started = int(time.time() * 1000) - 1000
    stage = "browser_packet"

    def checkpoint(value: str) -> None:
        report["current_stage"] = value
        Path(".phase1-api/browser-report-progress.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )

    checkpoint(stage)

    def inspect_tunnel(request: Any) -> None:
        if (
            urlsplit(request.url).path != "/api/error-reports"
            or request.method != "POST"
        ):
            return
        try:
            body = request.post_data or ""
            lines = body.rstrip("\n").split("\n")
            if (
                len(lines) != 3
                or len(body.encode()) > 16384
                or any(value in body for value in forbidden if value)
            ):
                raise ValueError("INVALID_BROWSER_PACKET")
            header, item, payload = (json.loads(value) for value in lines)
            if (
                item.get("type") != "event"
                or payload.get("message") != "BROWSER_RUNTIME_UNAVAILABLE"
                or header.get("event_id") != payload.get("event_id")
            ):
                raise ValueError("UNEXPECTED_BROWSER_EVENT")
            if set(payload) - {
                "event_id",
                "message",
                "level",
                "platform",
                "release",
                "sdk",
                "timestamp",
            }:
                raise ValueError("UNEXPECTED_BROWSER_CONTEXT")
            if not re.fullmatch(r"[0-9a-f]{40}", payload.get("release", "")):
                raise ValueError("BROWSER_RELEASE_MISSING")
            captured.update(
                privacy=True,
                client_event_id=payload["event_id"],
                release=payload["release"],
                body=body,
            )
        except Exception:  # noqa: BLE001 -- never echo browser packets or cookie-bearing request headers.
            captured["invalid"] = True

    try:
        # Observe actual traffic; routing overrides can stall keepalive SDK requests.
        page.on("request", inspect_tunnel)
        page.set_extra_http_headers({"traceparent": traceparent})
        with page.expect_response(
            lambda response: (
                urlsplit(response.url).path == "/api/error-reports"
                and response.request.method == "POST"
            ),
            timeout=25000,
        ) as pending:
            checkpoint("browser_trigger")
            page.evaluate(
                "setTimeout(() => { throw new Error('unit-private-marker'); }, 0)"
            )
            checkpoint("browser_trigger_returned")
        response = pending.value
        checkpoint("browser_response")
        if (
            response.status != 202
            or captured.get("invalid")
            or not captured.get("privacy")
        ):
            raise ValueError("BROWSER_ERROR_NOT_DELIVERED")
        # The SDK consumes response headers only; avoid waiting on its unused
        # keepalive response body in browser automation.
        event_id = response.headers.get("x-error-report-id", "")
        checkpoint("browser_receipt_header")
        if (
            not re.fullmatch(r"[0-9a-f]{32}", event_id)
            or event_id == captured["client_event_id"]
        ):
            raise ValueError("SERVER_EVENT_ID_NOT_REBUILT")
        report.update(
            client_packet_scrubbed=True,
            identifiers_regenerated=True,
            source_revision=captured["release"],
        )
        stage = "negative_tunnel_checks"
        checkpoint(stage)
        headers = {
            "Origin": origin,
            "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/x-sentry-envelope",
        }
        with httpx.Client(timeout=15, trust_env=False) as anonymous:
            anonymous_status = anonymous.post(
                origin + "/api/error-reports",
                headers=headers,
                content=captured["body"],
            ).status_code
            report["anonymous_http_status"] = anonymous_status
            if anonymous_status != 401:
                raise ValueError("ANONYMOUS_REPORT_ACCEPTED")
        foreign = page.request.post(
            origin + "/api/error-reports",
            headers={**headers, "Origin": "https://foreign.example.invalid"},
            data=captured["body"],
        )
        invalid = page.request.post(
            origin + "/api/error-reports", headers=headers, data="not-an-envelope"
        )
        oversized = page.request.post(
            origin + "/api/error-reports", headers=headers, data="x" * 16385
        )
        report["negative_http_statuses"] = {
            "foreign_origin": foreign.status,
            "malformed": invalid.status,
            "oversized": oversized.status,
        }
        # Managed WAF body-size protection can reject before the BFF reads it.
        if (
            foreign.status != 403
            or invalid.status != 400
            or oversized.status not in {400, 403, 413}
        ):
            raise ValueError("NEGATIVE_TUNNEL_CHECK_FAILED")
        report.update(
            anonymous_denied=True,
            foreign_origin_denied=True,
            malformed_and_oversized_rejected=True,
        )
        stage = "remote_receipt"
        checkpoint(stage)
        event: dict[str, Any] | None = None
        for attempt in range(10):
            try:
                candidate = cli_json(
                    ["api", f"projects/{destination}/events/{event_id}/"]
                )
                if isinstance(candidate, dict) and candidate.get("eventID") == event_id:
                    event = candidate
                    break
            except (RuntimeError, ValueError):
                pass
            if attempt < 9:
                time.sleep(5)
        if event is None:
            raise ValueError("EXACT_BROWSER_EVENT_NOT_RECEIVED")
        checks = privacy_shape(event, "BROWSER_RUNTIME_UNAVAILABLE")
        report["privacy_checks"] = checks
        tags = {tag["key"]: tag["value"] for tag in event.get("tags", [])}
        if (
            not all(checks.values())
            or tags.get("release") != captured["release"]
            or tags.get("environment") != "dev"
        ):
            raise ValueError("BROWSER_RECEIPT_PRIVACY_FAILED")
        issue = cli_json(["api", f"issues/{event['groupID']}/"])
        if issue.get("title") != "BROWSER_RUNTIME_UNAVAILABLE" or not issue.get(
            "permalink", ""
        ).startswith(f"https://{destination.split('/')[0]}.sentry.io/issues/"):
            raise ValueError("BROWSER_ISSUE_RECEIPT_INVALID")
        stage = "operational_trace"
        checkpoint(stage)
        names: set[str] = set()
        logs = session.client(
            "logs",
            config=Config(
                connect_timeout=4, read_timeout=10, retries={"max_attempts": 1}
            ),
        )
        for attempt in range(10):
            events = logs.filter_log_events(
                logGroupName="aws/spans",
                startTime=started,
                filterPattern=f"%{trace_id}|1-{trace_id[:8]}-{trace_id[8:]}%",
                limit=100,
            )
            for row in events.get("events", []):
                if any(value in row["message"] for value in forbidden if value):
                    raise ValueError("PRIVATE_MARKER_IN_OPERATIONAL_TRACE")
                inspect_span_names(json.loads(row["message"]), names)
            if "web.error-report.forward" in names:
                break
            if attempt < 9:
                time.sleep(5)
        if "web.error-report.forward" not in names:
            raise ValueError("BROWSER_OPERATIONAL_TRACE_MISSING")
        report.update(
            status="PASS",
            event_id=event_id,
            issue_url=issue["permalink"],
            issue_short_id=issue["shortId"],
            forwarding_trace_verified=True,
            account_tokens_deployed=False,
            public_test_route_added=False,
            stack_trace_intentionally_excluded=True,
        )
        return report
    except Exception:  # noqa: BLE001 -- never serialize vendor responses or browser exception text.
        report["failure_stage"] = stage
        raise RuntimeError("BROWSER_REPORTING_ACCEPTANCE_FAILED") from None
    finally:
        page.remove_listener("request", inspect_tunnel)
        page.set_extra_http_headers({})
        Path("docs/sentry-browser-verification.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
