"""Apply versioned ingestion DDL and bootstrap generated least-privilege credentials."""

import json
from pathlib import Path

import boto3  # type: ignore[import-untyped]
from app.database import begin_transaction
from app.migrations import apply


def main() -> None:
    session = boto3.Session(profile_name="default", region_name="us-east-1")
    if session.client("sts").get_caller_identity()["Account"] != "160885292760":
        raise ValueError("DEV_ACCOUNT_REQUIRED")
    cf = session.client("cloudformation")

    def outputs(name: str) -> dict[str, str]:
        stack = cf.describe_stacks(StackName=name)["Stacks"][0]
        tags = {i["Key"]: i["Value"] for i in stack["Tags"]}
        if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"} or any(
            tags.get(k) != v
            for k, v in {"Project": "verimed", "Env": "dev", "Tenant": "a"}.items()
        ):
            raise ValueError("TAGGED_DEV_STACK_REQUIRED")
        return {i["OutputKey"]: i["OutputValue"] for i in stack["Outputs"]}

    api, ingestion = outputs("CellWorklist"), outputs("CellIngestion")
    client = session.client("rds-data")
    connection = {
        "resourceArn": api["ClusterArn"],
        "secretArn": api["SecretArn"],
        "database": "verimed",
    }
    revisions = apply(client, connection)
    for output, username, roles in [
        ("WorkerSecretArn", "verimed_ingestion_worker", "verimed_ingestion"),
        (
            "AdmissionSecretArn",
            "verimed_simulator_writer",
            "verimed_simulator_api,verimed_mutation",
        ),
    ]:
        credential = json.loads(
            session.client("secretsmanager").get_secret_value(
                SecretId=ingestion[output]
            )["SecretString"]
        )
        password = credential["password"]
        if (
            credential["username"] != username
            or not isinstance(password, str)
            or not password.isascii()
            or not password.isalnum()
            or len(password) != 40
        ):
            raise ValueError("GENERATED_CREDENTIAL_REQUIRED")
        tx = begin_transaction(client, connection)
        finish = {
            "resourceArn": connection["resourceArn"],
            "secretArn": connection["secretArn"],
            "transactionId": tx,
        }
        try:
            # Only the two fixed usernames/role lists above and an ASCII-alphanumeric
            # generated password enter these bootstrap-only DDL statements.
            # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query
            client.execute_statement(
                **connection,
                transactionId=tx,
                sql="DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='"
                + username
                + "') THEN CREATE ROLE "
                + username
                + " LOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT; END IF; END $$",
            )
            # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query
            client.execute_statement(
                **connection,
                transactionId=tx,
                sql="ALTER ROLE "
                + username
                + " WITH NOSUPERUSER NOBYPASSRLS NOINHERIT PASSWORD '"
                + password
                + "'",
            )
            # nosemgrep: python.lang.security.audit.formatted-sql-query.formatted-sql-query
            client.execute_statement(
                **connection, transactionId=tx, sql="GRANT " + roles + " TO " + username
            )
            client.commit_transaction(**finish)
        except Exception:
            client.rollback_transaction(**finish)
            raise
    report = {
        "status": "BOOTSTRAPPED_NOT_YET_VERIFIED",
        "applied_revisions": revisions,
        "separate_admission_and_worker_credentials": True,
        "runtime_admin_credentials": False,
    }
    Path("docs/ingestion-schema-deployment.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 -- never expose credential-bearing SQL/provider exceptions
        print(json.dumps({"status": "FAIL", "error_type": type(error).__name__}))
        raise SystemExit(1) from None
