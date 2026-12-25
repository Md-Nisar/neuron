"""The setting and the per-company key of company workspaces (ADR 0023; WS-01.02)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from pydantic import SecretStr, ValidationError
from tests.conftest import jwt_settings

from neuron_agent.persistence import cli, migrations
from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.security.auth import Principal, member_key, principal_owner_key

KEY = "h" * 32
ACME = UUID("00000000-0000-4000-8000-00000000000a")
GLOBEX = UUID("00000000-0000-4000-8000-00000000000b")
POSTGRES: dict[str, Any] = {
    "checkpointer": "postgres",
    "postgres_dsn": SecretStr("postgresql://localhost/x"),
}


def _principal(subject: str = "user-1") -> Principal:
    return Principal(
        issuer="https://id.example.test",
        subject=subject,
        scopes=frozenset(),
        token_id=None,
        expires_at=datetime.now(UTC),
    )


def test_the_personal_key_never_changes() -> None:
    """A different value would orphan every thread, memory and knowledge base stored so far."""
    assert principal_owner_key(_principal(), KEY) == (
        "9d3e3047317ded2c59727fb0f963bb488e554a28e4673d5c2d6f6730bf9df17a"
    )


def test_the_member_key_never_changes() -> None:
    """Its derived secret and message are fixed: members' stored keys must keep matching."""
    assert member_key(_principal(), ACME, KEY) == (
        "e738c853afbc528383051bfdd9560ee147cac092c8509eb01a985cb62357f33f"
    )


def test_a_person_has_another_key_in_each_company() -> None:
    keys = {
        principal_owner_key(_principal(), KEY),
        member_key(_principal(), ACME, KEY),
        member_key(_principal(), GLOBEX, KEY),
        member_key(_principal("user-2"), ACME, KEY),
        member_key(_principal(), ACME, "k" * 32),
    }
    assert len(keys) == 5
    assert all(len(key) == 64 and int(key, 16) for key in keys)


@pytest.mark.parametrize("ending", [ACME.hex, str(ACME), "\x1f" + str(ACME)])
def test_no_login_name_makes_a_member_key(ending: str) -> None:
    ours = member_key(_principal(), ACME, KEY)
    assert principal_owner_key(_principal("user-1" + ending), KEY) != ours


def test_workspaces_are_off_by_default_and_need_postgres_and_login() -> None:
    assert jwt_settings().workspaces_enabled is False
    with pytest.raises(ValidationError, match="APP_WORKSPACES_ENABLED"):
        jwt_settings(workspaces_enabled=True)
    with pytest.raises(ValidationError, match="APP_WORKSPACES_ENABLED"):
        jwt_settings(workspaces_enabled=True, auth_mode="none", **POSTGRES)
    with pytest.raises(ValidationError, match="SETUP_ON_STARTUP"):
        jwt_settings(workspaces_enabled=True, checkpointer_setup_on_startup=True, **POSTGRES)
    assert jwt_settings(workspaces_enabled=True, **POSTGRES).workspaces_enabled is True


@pytest.mark.parametrize("enabled", [False, True])
def test_setup_and_start_up_check_the_database_role_outside_production(
    enabled: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = jwt_settings(
        workspaces_enabled=enabled,
        knowledge_enabled=True,
        postgres_migration_dsn=SecretStr("postgresql://localhost/x"),
        **POSTGRES,
    )
    persistence = build_persistence(settings)
    assert persistence.check_knowledge is enabled  # row-level security keeps companies apart
    assert persistence.app_role == ("neuron_app" if enabled else None)
    assert (persistence.identity_check is not None) is enabled

    seen: dict[str, Any] = {}

    async def fake_run_setup(dsn: str, **kwargs: Any) -> list[int]:
        seen.update(kwargs)
        return []

    monkeypatch.setattr(migrations, "run_setup", fake_run_setup)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    cli.main(["setup"])
    assert seen["require_app_role"] is enabled
