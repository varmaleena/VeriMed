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


def privacy_shape(
    event: dict[str, Any], expected_message: str = "TELEMETRY_SELF_TEST"
) -> dict[str, bool]:
    interfaces = {entry["type"] for entry in event.get("entries", [])}
    user = event.get("user") or {}

    def populated(value: Any) -> bool:
        if isinstance(value, dict):
            return any(populated(child) for child in value.values())
        if isinstance(value, list):
            return any(populated(child) for child in value)
        return value is not None and value != ""

    contexts = event.get("contexts") or {}
    generated = contexts.get("trace") or {}
    trace_only = not contexts or (
        set(contexts) == {"trace"}
        and set(generated) <= {"trace_id", "span_id", "status", "type"}
        and bool(re.fullmatch(r"[0-9a-f]{32}", generated.get("trace_id", "")))
        and bool(re.fullmatch(r"[0-9a-f]{16}", generated.get("span_id", "")))
        and generated.get("status") in {"unknown", "ok", "unset"}
        and generated.get("type") == "trace"
    )
    checks = {
        "categorical_message_only": event.get("message") == expected_message,
        "no_request_exception_breadcrumb_interfaces": not interfaces
        & {"request", "exception", "breadcrumbs", "threads"},
        "no_user_identifiers_or_geo": not populated(user),
        "no_extra_context": not event.get("context"),
        "only_opaque_generated_trace_context": trace_only,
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
        if any(
            name in env
            for name in ("SENTRY_AUTH_TOKEN", "SENTRY_HANDOFF", "SENTRY_DSN")
        ):
            raise ValueError("UNEXPECTED_DEPLOYED_CREDENTIAL")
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
            lambda_code_sha256_base64=settings["CodeSha256"],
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
