"""Live dev PrivateLink checks. Persist metadata only; never clinical fixtures or credentials."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3  # type: ignore[import-untyped]
from cks.schemas import DrugQuery, NormalizationResult


def verify(drug: str) -> dict[str, Any]:
    query = DrugQuery(drug_text=drug)
    session = boto3.Session(profile_name="default", region_name="us-east-1")
    if session.client("sts").get_caller_identity()["Account"] != "160885292760":
        raise ValueError("Only the existing authorized account may be tested")
    cf = session.client("cloudformation")

    def outputs(name: str, tenant: str) -> dict[str, str]:
        stack = cf.describe_stacks(StackName=name)["Stacks"][0]
        tags = {item["Key"]: item["Value"] for item in stack["Tags"]}
        if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"} or any(
            tags.get(k) != v
            for k, v in {"Project": "verimed", "Env": "dev", "Tenant": tenant}.items()
        ):
            raise ValueError("Only stable tagged dev stacks may be tested")
        return {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}

    cell, hub = outputs("CellCksAccess", "a"), outputs("HubCKS", "hub")
    client = session.client("lambda")

    def call(function: str, mode: str) -> dict[str, Any]:
        response = client.invoke(
            FunctionName=function,
            InvocationType="RequestResponse",
            LogType="None",
            Payload=json.dumps(
                {"operation": "normalize", "query": query.model_dump(), "mode": mode}
            ).encode(),
        )
        stream = response["Payload"]
        try:
            raw = stream.read(2_000_001)
            if response.get("FunctionError") or len(raw) > 2_000_000:
                raise ValueError("Private diagnostic invocation failed")
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise TypeError("Invalid diagnostic response")
            return value
        finally:
            stream.close()

    checks: list[str] = []
    try:
        first = call(cell["AuthorizedFunction"], "SIGNED")
        second = call(cell["AuthorizedFunction"], "SIGNED")
        if first.get("http_status") != 200 or second.get("http_status") != 200:
            raise ValueError("Authorized private call did not succeed")
        result = NormalizationResult.model_validate(first["reference"])
        repeated = NormalizationResult.model_validate(second["reference"])
        if (
            result.status not in {"RESOLVED", "REVIEW_REQUIRED"}
            or not result.candidates
            or not result.sources
        ):
            raise ValueError("Live source-cited normalization was not available")
        checks.append("signed_cell_role_reached_real_reference_service")
        if result.model_dump(mode="json") != repeated.model_dump(mode="json"):
            raise ValueError("Fresh cache provenance was not preserved")
        checks.append("repeated_lookup_preserved_remote_cache_provenance")
        for name, function, mode in (
            ("unsigned_call_denied", cell["AuthorizedFunction"], "UNSIGNED"),
            ("unapproved_role_denied", cell["DeniedFunction"], "SIGNED"),
        ):
            value = call(function, mode)
            if value.get("http_status") != 403 or value.get("outcome") != "DENIED":
                raise ValueError("A negative private authorization check failed")
            checks.append(name)
        endpoint = session.client("ec2").describe_vpc_endpoints(
            VpcEndpointIds=[cell["EndpointId"]]
        )["VpcEndpoints"][0]
        if (
            endpoint["State"] != "available"
            or endpoint["VpcEndpointType"] != "Interface"
            or endpoint["PrivateDnsEnabled"]
        ):
            raise ValueError("Private endpoint configuration differs from the design")
        checks.append("private_endpoint_preserves_public_api_dns")
        settings = client.get_function_configuration(FunctionName=hub["ApiRuntimeArn"])
        vpc = settings["VpcConfig"]["VpcId"]
        routes = session.client("ec2").describe_route_tables(
            Filters=[{"Name": "vpc-id", "Values": [vpc]}]
        )["RouteTables"]
        if any(
            route.get("NatGatewayId") or route.get("GatewayId", "").startswith("igw-")
            for table in routes
            for route in table["Routes"]
        ):
            raise ValueError(
                "The private reference runtime has general internet routing"
            )
        api = session.client("apigateway").get_rest_api(restApiId=hub["ApiId"])
        if api["endpointConfiguration"]["types"] != ["PRIVATE"]:
            raise ValueError("The reference API is not private")
        checks.append(
            "reference_api_private_and_runtime_has_no_nat_or_internet_gateway"
        )
        return {
            "status": "PASS",
            "verified_at": datetime.now(UTC).isoformat(),
            "topology": "single_account_dev",
            "cross_account_isolation_verified": False,
            "query_sha256": hashlib.sha256(query.drug_text.encode()).hexdigest(),
            "normalization_status": result.status,
            "candidate_rxcuis": [item.rxcui for item in result.candidates],
            "source_count": len(result.sources),
            "checks": checks,
            "clinical_records_created": False,
        }
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--drug",
        required=True,
        help="Public drug name/strength only; never patient notes or identifiers",
    )
    args = parser.parse_args()
    try:
        report = verify(args.drug)
    except Exception:  # noqa: BLE001 -- provider/SDK exceptions can contain payloads or credential details.
        report = {
            "status": "FAIL",
            "reason": "PRIVATE_CKS_ACCEPTANCE_FAILED",
            "verified_at": datetime.now(UTC).isoformat(),
        }
    Path("docs/cks-private-verification.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report))
    raise SystemExit(0 if report["status"] == "PASS" else 1)
