"""Operator commands create tenants through the schema-owner connection."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.core.config import Settings
from tests.integration.conftest import Api, TestDatabaseSettings


@pytest.fixture
def owner_settings(test_database: TestDatabaseSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    assert test_database.database_url is not None
    settings = Settings(
        _env_file=None,
        environment="test",
        migration_database_url=test_database.database_url,
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)


def test_a_provisioned_tenant_can_sign_in_and_invite_a_reviewer(
    owner_settings: None, client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    slug = f"cli-{uuid4().hex[:10]}"

    assert (
        cli.main(
            [
                "create-tenant",
                "--name",
                "Example Lab",
                "--slug",
                slug,
                "--admin-subject",
                f"{slug}-owner",
                "--admin-name",
                "Lab Owner",
            ]
        )
        == 0
    )
    created = json.loads(capsys.readouterr().out)

    me = Api(client, f"{slug}-owner").get("/me")
    assert me["tenant_id"] == created["tenant_id"]
    [role] = me["roles"]
    assert role["organization_id"] == created["organization_id"]
    assert role["organization_name"] == "Example Lab"
    assert role["role"] == "org_admin"

    arguments = [
        "add-user",
        "--tenant-id",
        created["tenant_id"],
        "--organization-id",
        created["organization_id"],
        "--subject",
        f"{slug}-reviewer",
        "--name",
        "A Reviewer",
        "--role",
        "reviewer",
    ]
    assert cli.main(arguments) == 0
    capsys.readouterr()
    assert Api(client, f"{slug}-reviewer").get("/me")["roles"][0]["role"] == "reviewer"

    # The same identity cannot be registered twice, in this tenant or any other.
    assert cli.main(arguments) == 1
    assert "already registered" in capsys.readouterr().err


def test_a_tenant_slug_is_unique(owner_settings: None, capsys: pytest.CaptureFixture[str]) -> None:
    slug = f"cli-{uuid4().hex[:10]}"
    arguments = ["create-tenant", "--name", "Lab", "--slug", slug, "--admin-name", "Owner"]

    assert cli.main([*arguments, "--admin-subject", f"{slug}-first"]) == 0
    assert cli.main([*arguments, "--admin-subject", f"{slug}-second"]) == 1
    assert "already exists" in capsys.readouterr().err
