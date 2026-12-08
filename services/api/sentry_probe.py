"""Invoke the deployed API's IAM-only smoke event and verify its exact Sentry receipt."""

import argparse
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3  # type: ignore[import-untyped]
from sentry_destination import cli_json, dev_stack, target


def privacy_shape(event: dict[str, Any]) -> dict[str, bool]:
    interfaces = {entry["type"] for entry in event.get("entries", [])}
    user = event.get("user") or {}
    checks = {
        "categorical_message_only": event.get("message") == "TELEMETRY_SELF_TEST",
        "no_request_exception_breadcrumb_interfaces": not interfaces
        & {"request", "exception", "breadcrumbs", "threads"},
        "no_user_identifiers": not any(user.values()),
        "no_extra_context": not event.get("context"),
        "no_attachments": not event.get("attachments"),
    }
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=target)
    parser.add_argument("--profile", default="default")
    args = parser.parse_args()
    report: dict[str, Any] = {
        "status": "FAIL",
        "verified_at": datetime.now(UTC).isoformat(),
        "target": args.target,
    }
    stage = "preflight"
    try:
        session = boto3.Session(profile_name=args.profile, region_name="us-east-1")
        _, outputs = dev_stack(session)
        client = session.client("lambda")
        settings = client.get_function_configuration(
            FunctionName=outputs["ApiFunctionName"]
        )
        env = settings["Environment"]["Variables"]
        if (
            settings.get("LastUpdateStatus") != "Successful"
            or env.get("SENTRY_DSN_SECRET_ARN") != outputs["ErrorReportingSecretArn"]
        ):
            raise ValueError("DESTINATION_NOT_DEPLOYED")
        release = env["SENTRY_RELEASE"]
        if not re.fullmatch(r"[0-9a-f]{40}", release):
            raise ValueError("INVALID_RELEASE")
        stage = "invoke"
        response = client.invoke(
            FunctionName=outputs["ApiFunctionName"],
            InvocationType="RequestResponse",
            LogType="None",
            Payload=b'{"source":"verimed.telemetry.self-test"}',
        )
        stream = response["Payload"]
        try:
            raw = stream.read(2049)
            if len(raw) > 2048 or response.get("FunctionError"):
                raise ValueError("PRIVATE_SELF_TEST_FAILED")
            result = json.loads(raw)
        finally:
            stream.close()
            client.close()
        event_id = result.get("event_id", "")
        if result.get("status") != "EMITTED" or not re.fullmatch(
            r"[0-9a-f]{32}", event_id
        ):
            raise ValueError("SELF_TEST_NOT_EMITTED")
        stage = "remote_receipt"
        event: dict[str, Any] | None = None
        for attempt in range(10):
            try:
                candidate = cli_json(
                    ["api", f"projects/{args.target}/events/{event_id}/"]
                )
                if isinstance(candidate, dict) and candidate.get("eventID") == event_id:
                    event = candidate
                    break
            except (RuntimeError, ValueError):
                pass
            if attempt < 9:
                time.sleep(5)
        if event is None:
            raise ValueError("EXACT_EVENT_NOT_RECEIVED")
        stage = "privacy"
        checks = privacy_shape(event)
        report["privacy_checks"] = checks
        tags = {tag["key"]: tag["value"] for tag in event.get("tags", [])}
        if (
            not all(checks.values())
            or tags.get("environment") != "dev"
            or tags.get("release") != release
        ):
            raise ValueError("RECEIVED_EVENT_SHAPE_INVALID")
        stage = "issue_receipt"
        issue_id = event.get("groupID")
        if not isinstance(issue_id, str) or not issue_id.isdigit():
            raise ValueError("ISSUE_RECEIPT_MISSING")
        issue = cli_json(["api", f"issues/{issue_id}/"])
        org = args.target.split("/")[0]
        url = issue.get("permalink", "")
        if (
            not url.startswith(f"https://{org}.sentry.io/issues/")
            or issue.get("title") != "TELEMETRY_SELF_TEST"
        ):
            raise ValueError("ISSUE_RECEIPT_INVALID")
        report.update(
            status="PASS",
            source_revision=release,
            event_id=event_id,
            issue_id=issue_id,
            issue_short_id=issue["shortId"],
            issue_title=issue["title"],
            issue_url=url,
            runtime="deployed_api_lambda",
            account_tokens_deployed=False,
            public_test_route_added=False,
            stack_trace_intentionally_excluded=True,
        )
    except Exception:  # noqa: BLE001 -- never print AWS/Sentry response bodies, tokens or exception text.
        report["failure_stage"] = stage
    Path("docs/sentry-api-verification.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
