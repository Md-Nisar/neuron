"""Calls on workspaces' own sources never take every slot, and a half-set store stops the start
(ADR 0024 decision 7; DG-05.07)."""

from __future__ import annotations

import threading
from pathlib import Path

import anyio
import pytest

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import app, manage
from neuron_agent.data_gateway.auth import Caller, Workspace
from neuron_agent.data_gateway.contract import Envelope, Status


def _caller(subject: str, workspace: Workspace | None) -> Caller:
    return Caller(subject, "idp", frozenset(), "run", workspace)


def _company(name: str, role: str = "member") -> Workspace:
    return Workspace(company_id=name, role=role)


def test_a_workspace_and_all_of_them_have_limits_and_operators_keep_a_share() -> None:
    admission = app._Admission(total=8, per_user=2)
    finish = threading.Event()
    refused: list[str] = []

    def work() -> Envelope:
        finish.wait(5)
        return Envelope(status=Status.OK, source_id="s")

    async def call(name: str, who: Caller) -> None:
        try:
            await admission.run(who, work)
        except app._Refused:
            refused.append(name)

    async def main() -> None:
        async with anyio.create_task_group() as calls:

            async def start(name: str, who: Caller) -> None:
                calls.start_soon(call, name, who)
                await anyio.sleep(0.02)

            # One company, three people with different roles: together they get two.
            for person, role in (("1", "member"), ("2", "admin"), ("3", "owner")):
                await start(f"a{person}", _caller(f"a{person}", _company("a", role)))
            assert refused == ["a3"]
            for company in ("b", "b", "c", "c"):
                await start(company, _caller(f"{company}{len(refused)}", _company(company)))
            assert refused == ["a3"]
            await start("d", _caller("d", _company("d")))  # six of eight are all they get
            assert refused == ["a3", "d"]
            for operator in ("x", "y"):
                await start(operator, _caller(operator, None))
            assert refused == ["a3", "d"]
            finish.set()

    anyio.run(main)
    assert not admission._by_workspace and not admission._by_user


def test_running_questions_do_not_stop_a_source_from_being_turned_off() -> None:
    admission = app._Admission(total=8, per_user=2)
    finish = threading.Event()

    async def main() -> None:
        async with anyio.create_task_group() as calls:
            for member in ("1", "2"):
                calls.start_soon(
                    admission.run, _caller(member, _company("a")), lambda: finish.wait(5)
                )
            await anyio.sleep(0.02)
            admin = _caller("3", _company("a", "admin"))
            try:
                with pytest.raises(app._Refused):
                    await admission.run(admin, lambda: "asked")
                assert await admission.run(admin, lambda: "off", stops=True) == "off"
            finally:
                finish.set()

    anyio.run(main)
    assert not admission._by_workspace and not admission._by_user


def test_one_companys_admins_cannot_use_up_the_tests_of_the_others() -> None:
    limit = manage._Limit()

    def allowed(person: str, company: str | None) -> bool:
        return limit.allow(person, company, each=2, per_company=3, overall=5)

    assert [allowed(f"a{n}", "a") for n in range(4)] == [True, True, True, False]
    assert allowed("b1", "b")
    assert allowed("p1", None)
    assert not allowed("c1", "c")  # the limit for all of them still holds


@pytest.mark.parametrize("missing", ["_sources_password", "key_id", "_sources_key_k1"])
def test_a_half_set_store_stops_the_start(missing: str, tmp_path: Path) -> None:
    (tmp_path / "_sources_password").write_text("p")
    (tmp_path / "_sources_key_k1").write_text("a1" * 32)
    (tmp_path / missing).unlink(missing_ok=True)
    settings = DataGatewaySettings(  # type: ignore[call-arg]
        _env_file=None,
        secrets_dir=tmp_path,
        sources_dsn="host=127.0.0.1 port=1 dbname=x",
        sources_key_id=None if missing == "key_id" else "k1",
    )
    with pytest.raises(ValueError, match="key|_sources_password"):
        app.create_app(settings)
