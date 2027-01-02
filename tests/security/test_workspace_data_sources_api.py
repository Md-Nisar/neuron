"""Neuron's routes for a workspace's own data source (ADR 0024 decisions 4 and 12; DG-05.09).

A function plays the Data Gateway here; `test_postgres_data_gateway_api.py` runs the real one.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import jwt
import pytest
import structlog
from pydantic import ValidationError
from tests.conftest import ACME, FakeWorkspaces, JwtApi, bearer, enable_workspaces, jwt_settings
from tests.data_gateway_support import KEY_PEM
from tests.security.test_telemetry_leaks import captured as captured  # the fixture

import neuron_agent.api.main as api_main
from neuron_agent.errors.base import PersistenceError
from neuron_agent.observability.audit import recording
from neuron_agent.services.data_sources import DataSources

PASSWORD = "marked-password-7731"  # noqa: S105
HOST, LOGIN = "db.marked-host.example", "marked_login"
SOURCE = f"ws_{'a' * 32}"
SCOPES = "threads:read data:connect"
ROOT = "/v1/workspace/data-sources"
PLACE = {"host": HOST, "dbname": "shop", "username": LOGIN}
CHANGES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", ROOT, {"title": "T", "place": PLACE, "password": PASSWORD}),
    ("PATCH", f"{ROOT}/{SOURCE}", {"version": 1, "place": PLACE, "password": PASSWORD}),
    ("PUT", f"{ROOT}/{SOURCE}/tables", {"version": 1, "tables": {"public.a": {}}}),
    ("PUT", f"{ROOT}/{SOURCE}/definitions", {"version": 1, "definitions": []}),
    ("PUT", f"{ROOT}/{SOURCE}/state", {"version": 1, "on": True}),
    ("DELETE", f"{ROOT}/{SOURCE}", None),
]
MANAGING = [*CHANGES, ("GET", f"{ROOT}/{SOURCE}/tables", None)]
OPTIONS: dict[str, Any] = {
    "workspace_data_sources_enabled": True,
    "data_gateway_url": "http://gateway.test",
    "data_gateway_service_token": "s" * 40,
    "identity_assertion_key": KEY_PEM,
    "identity_assertion_issuer": "https://neuron.example.test",
}


class FakeGateway:
    def __init__(self) -> None:
        self.reply: tuple[int, dict[str, Any]] = (200, {"status": "ok", "source_id": SOURCE})
        self.sources: list[dict[str, Any]] | None = None  # what a list gives, if not `reply`
        self.asked: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    async def post(
        self, path: str, body: dict[str, Any], *, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        claims = jwt.decode(headers["Neuron-Identity"], options={"verify_signature": False})
        self.asked.append((path, body, claims))
        if self.sources is not None and path.endswith("list_managed_sources"):
            return 200, json.dumps({"status": "ok", "sources": self.sources}).encode()
        return self.reply[0], json.dumps(self.reply[1]).encode()

    async def aclose(self) -> None:
        pass


class Company:
    def __init__(
        self, api: JwtApi, people: FakeWorkspaces, gateway: FakeGateway, token: Callable[..., str]
    ) -> None:
        self.api, self.people, self.gateway, self.token = api, people, gateway, token

    def role(self, role: Any) -> None:
        for (place, _), key in self.people.rows.items():
            if place == ACME:
                self.people.roles[key] = role

    def __call__(
        self, method: str, path: str, body: Any = None, scopes: str = SCOPES, personal: bool = False
    ) -> Any:
        sent = bearer(self.token("alice", scopes=scopes))
        if not personal:
            sent["X-Workspace-Id"] = str(ACME)
        return self.api.client.request(method, path, json=body, headers=sent)


@pytest.fixture
def company(
    jwt_api_factory: Callable[..., JwtApi],
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> Company:
    api = jwt_api_factory(**OPTIONS)
    people = enable_workspaces(monkeypatch, api.settings)
    sources, gateway = DataSources(api.settings, lambda: people), FakeGateway()
    monkeypatch.setattr(sources, "_client", gateway)
    monkeypatch.setattr(api_main, "data_sources", sources)
    made = Company(api, people, gateway, make_token)
    made.role("admin")
    return made


@pytest.mark.parametrize(("method", "path", "body"), MANAGING)
def test_only_an_owner_or_admin_with_the_permission_manages(
    company: Company, method: str, path: str, body: dict[str, Any] | None
) -> None:
    if method == "GET":
        company.gateway.reply = (200, {"status": "ok"})
    events: list[Any] = []
    with recording(events.append):
        company.role("member")
        refused = company(method, path, body)
        company.role("admin")
        no_permission = company(method, path, body, scopes="threads:read")
    assert (refused.status_code, no_permission.status_code) == (403, 403)
    assert company.gateway.asked == []
    assert [e["outcome"] for e in events if e["event"] == "data_source_managed"] == ["denied"]
    for role in ("admin", "owner"):
        company.role(role)
        assert company(method, path, body).status_code < 300
    assert company(method, path, body, personal=True).status_code < 300
    claims = [asked[2] for asked in company.gateway.asked]
    assert [c.get("workspace_role") for c in claims] == ["admin", "owner", None]
    assert [c.get("workspace") for c in claims] == [str(ACME), str(ACME), None]
    assert claims[2]["owner"] and {c["aud"] for c in claims} == {"neuron-data-gateway-workspace"}
    # Demoted, then removed: refused at the next request.
    company.role("member")
    assert company(method, path, body).status_code == 403
    company.people.rows.clear()
    assert company(method, path, body).status_code == 404
    assert len(company.gateway.asked) == 3


def test_a_member_may_list(company: Company) -> None:
    company.role("member")
    row = {"source_id": SOURCE, "title": "Shop", "state": "on"}
    company.gateway.reply = (200, {"status": "ok", "sources": [row]})
    listed = company("GET", ROOT, scopes="threads:read")
    assert listed.json()["sources"] == [
        {**row, "details": None, "definitions": [], "change_password": False}
    ]
    defined = {"definitions": [{"name": "Leaver", "text": "Anyone who left."}]}
    company.gateway.reply = (200, {"status": "ok", "sources": [{**row, **defined}]})
    assert company("GET", ROOT).json()["sources"][0]["definitions"] == defined["definitions"]
    # Even if the gateway said too much.
    details = {"version": 1, "place": PLACE, "tables": {}}
    company.gateway.reply = (200, {"status": "ok", "sources": [{**row, "details": details}]})
    for role, scopes in (("member", SCOPES), ("admin", "threads:read")):
        company.role(role)
        assert HOST not in company("GET", ROOT, scopes=scopes).text
    assert HOST in company("GET", ROOT).text


@pytest.mark.parametrize(("method", "path", "body"), CHANGES)
def test_a_change_is_audited_with_who_where_and_which(
    company: Company, method: str, path: str, body: dict[str, Any] | None
) -> None:
    company.gateway.reply = (200, {"status": "ok", "source_id": SOURCE, "version": 2})
    events: list[Any] = []
    with recording(events.append):
        assert company(method, path, body).status_code < 300
        company.gateway.reply = (200, {"status": "error", "problem": "wrong_login"})
        assert company(method, path, body).status_code == 422
        company.gateway.reply = (503, {"status": "error", "reason_code": "timeout"})
        assert company(method, path, body).status_code == 503
        company.gateway.reply = (200, {"status": "ok", "source_id": "not one of ours"})
        assert company(method, path, body).status_code == 503
    done, refused, late, odd = (e for e in events if e["event"] == "data_source_managed")
    for event in (late, odd):
        assert (event["outcome"], event["reason"]) == ("error", "data_sources_unavailable")
    assert "not one of ours" not in str(odd)
    assert (done["outcome"], done["resource_id"]) == ("allowed", SOURCE)
    assert (refused["outcome"], refused["reason"]) == ("denied", "data_source_wrong_login")
    for event in (done, refused):
        assert event["actor"] and event["workspace_id"] == str(ACME)
        assert HOST not in str(event) and LOGIN not in str(event)


def test_a_value_list_needs_an_agreement_which_is_audited(company: Company) -> None:
    company.gateway.reply = (200, {"status": "ok", "source_id": SOURCE, "version": 2})
    column = {"type": "text", "show": "listed"}
    body: dict[str, Any] = {"version": 1, "tables": {"public.a": {"region": column}}}
    events: list[Any] = []
    with recording(events.append):
        assert company("PUT", f"{ROOT}/{SOURCE}/tables", body).status_code == 422
        assert company.gateway.asked == []
        agreed = {**body, "share_values": True}
        assert company("PUT", f"{ROOT}/{SOURCE}/tables", agreed).status_code == 200
    [event] = (e for e in events if e["event"] == "data_source_managed")
    assert (event["action"], event["outcome"]) == ("data:share_source_values", "allowed")


def test_a_definition_is_checked_and_its_text_is_not_audited(company: Company) -> None:
    company.gateway.reply = (200, {"status": "ok", "source_id": SOURCE, "version": 2})

    def save(*definitions: tuple[str, str]) -> int:
        body = {"version": 1, "definitions": [{"name": n, "text": t} for n, t in definitions]}
        code: int = company("PUT", f"{ROOT}/{SOURCE}/definitions", body).status_code
        return code

    events: list[Any] = []
    with recording(events.append):
        for bad in (
            [("Leaver", "a\nb")],
            [("Leaver", "a\u2028b")],
            [("Leaver", "a\u202eb")],
            [("Leaver", "a\U000e0061")],  # a tag character
            [("Leaver", "a\u200bb")],
            [("Leaver", " ")],
            [("", "a")],
            [("L" * 61, "a")],
            [("Leaver", "a" * 301)],
            [("Leaver", "a"), ("leaver ", "b")],
            [(f"n{n}", "a") for n in range(51)],
        ):
            assert save(*bad) == 422, bad
        assert company.gateway.asked == []
        assert save((" Leaver ", "marked-text"), ("नेपाली\u200d", "x")) == 200
    sent = company.gateway.asked[0][1]["definitions"]
    assert sent == [{"name": "Leaver", "text": "marked-text"}, {"name": "नेपाली\u200d", "text": "x"}]
    [event] = (e for e in events if e["event"] == "data_source_managed")
    assert (event["action"], event["outcome"]) == ("data:save_source_definitions", "allowed")
    assert event["actor"] and "marked-text" not in str(events)


def test_the_password_is_sent_to_the_gateway_and_found_nowhere_else(
    company: Company, captured: Any
) -> None:
    spans, reader = captured
    events: list[Any] = []
    said: list[str] = []
    wrong: list[dict[str, Any]] = [
        {PASSWORD: 1},
        {"password": [PASSWORD]},
        {"password": PASSWORD + "\0"},
        {"password": PASSWORD, "title": "T\n", "place": PLACE},
        {"version": 1, "tables": {PASSWORD: {PASSWORD: PASSWORD}}},
    ]
    replies: list[tuple[int, dict[str, Any]]] = [
        (200, {"status": "ok", "source_id": SOURCE}),
        (200, {"status": "error", "problem": "wrong_login"}),
        (200, {"status": "ok", "password": PASSWORD}),
        (500, {"status": "error", "message": PASSWORD}),
    ]
    with recording(events.append), structlog.testing.capture_logs() as logs:
        for method, path, body in [*MANAGING, ("GET", ROOT, None)]:
            for reply in replies:
                company.gateway.reply = reply
                for sent in [body, *({**(body or {}), **more} for more in wrong)]:
                    response = company(method, path, sent)
                    said.append(f"{response.text} {response.headers}")
    assert company.gateway.asked[0][1]["password"] == PASSWORD
    everything = f"{said} {events} {logs} {[s.to_json() for s in spans.get_finished_spans()]}"
    everything += str(reader.get_metrics_data())
    assert "data_source_managed" in everything and "validation_error" in everything
    for hidden in (PASSWORD, HOST, LOGIN):
        assert hidden not in everything


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ((200, {"status": "error", "problem": "changed_meanwhile"}), (409, "changed_meanwhile")),
        ((200, {"status": "error", "problem": "too_many_tests"}), (429, "too_many_tests")),
        ((200, {"status": "error", "problem": "too_many_sources"}), (409, "too_many_sources")),
        ((200, {"status": "error", "problem": "unreachable"}), (422, "unreachable")),
        ((200, {"status": "denied", "reason_code": "source_forbidden"}), (404, "not_found")),
    ],
)
def test_the_gateways_codes_become_neurons_errors(
    company: Company, reply: tuple[int, dict[str, Any]], expected: tuple[int, str]
) -> None:
    company.gateway.reply = reply
    response = company("DELETE", f"{ROOT}/{SOURCE}")
    assert (response.status_code, response.json()["detail"]) == (
        expected[0],
        f"data_source_{expected[1]}",
    )


def test_the_audit_tells_on_from_off_and_names_a_refused_source(company: Company) -> None:
    events: list[Any] = []
    with recording(events.append):
        for on in (True, False):
            company("PUT", f"{ROOT}/{SOURCE}/state", {"version": 1, "on": on})
        company.gateway.reply = (200, {"status": "denied", "reason_code": "source_forbidden"})
        company("DELETE", f"{ROOT}/{SOURCE}")
    assert [(e["action"], e["outcome"], e["resource_id"]) for e in events] == [
        ("data:turn_on_source", "allowed", SOURCE),
        ("data:turn_off_source", "allowed", SOURCE),
        ("data:delete_source", "denied", SOURCE),
    ]


def test_a_member_learns_nothing_from_an_id_of_another_form(company: Company) -> None:
    company.role("member")
    assert company("DELETE", f"{ROOT}/acme").status_code == 403


def test_who_typed_a_password_is_kept_before_the_gateway_has_it(company: Company) -> None:
    connect, edit = CHANGES[0], CHANGES[1]
    typed = company.people.typed
    company.gateway.reply = (200, {"status": "error", "problem": "wrong_login"})
    assert company(*connect).status_code == 422
    assert [source for _, _, source in typed] == [None]  # this company may have had a source
    company.gateway.reply = (200, {"status": "ok", "source_id": SOURCE, "version": 1})
    assert company(*connect).status_code == 201
    assert company(*edit).status_code == 200
    assert company("PATCH", edit[1], {"version": 1, "title": "New"}).status_code == 200
    assert company(*connect, personal=True).status_code == 201
    assert [source for _, _, source in typed] == [None, SOURCE, SOURCE]
    assert {place for place, _, _ in typed} == {ACME} and PASSWORD not in str(typed)

    company.gateway.reply = (503, {"status": "error", "reason_code": "timeout"})
    assert company(*edit).status_code == 503  # perhaps changed, so it counts as typed
    assert typed[-1][2] == SOURCE

    async def fails(place: Any) -> Any:
        raise PersistenceError("down")

    company.people.typing_password = fails  # type: ignore[method-assign]
    asked = len(company.gateway.asked)
    assert company(*connect).status_code == 503  # no record, so nothing is sent
    assert len(company.gateway.asked) == asked


def test_only_who_manages_is_reminded_to_change_a_password(company: Company) -> None:
    row = {"source_id": SOURCE, "title": "Shop", "state": "on", "details": None}
    company.gateway.reply = (200, {"status": "ok", "sources": [row]})
    company.people.typed = [(ACME, "f" * 64, SOURCE)]  # someone who left
    [listed] = company("GET", ROOT).json()["sources"]
    assert listed["change_password"] is True
    assert "f" * 12 not in str(listed)
    company.role("member")
    assert company("GET", ROOT).json()["sources"][0]["change_password"] is False


DOWN = (503, {"status": "error", "reason_code": "timeout"})


def test_erasing_a_persons_data_deletes_their_own_source_or_says_it_could_not(
    company: Company,
) -> None:
    def erase(personal: bool = True) -> tuple[Any, bool]:
        reply = company("DELETE", "/v1/me/threads", scopes="data:erase", personal=personal)
        assert reply.status_code == 200, reply.text
        return reply.json()["data_sources_erased"], reply.json()["complete"]

    assert erase() == (None, True) and company.gateway.asked == []
    done = company.gateway.reply
    assert company(*CHANGES[0], personal=True).status_code == 201
    company.gateway.asked.clear()
    assert erase(personal=False) == (None, True)  # the company's stay
    assert company.gateway.asked == []

    company.gateway.reply = DOWN
    assert erase() == (False, False)
    company.gateway.reply = done
    company.gateway.asked.clear()
    assert erase() == (True, True)
    assert [asked[0] for asked in company.gateway.asked] == ["/v1/delete_own_sources"]
    assert company.people.personal == {} and erase() == (None, True)

    # One whose answer never came may be stored after the erase, so that is not called done.
    company.gateway.reply = DOWN
    assert company(*CHANGES[0], personal=True).status_code == 503
    company.gateway.reply = done
    assert erase() == (False, False)


def test_a_refused_or_deleted_personal_source_leaves_no_trace_that_it_may_exist(
    company: Company,
) -> None:
    done = company.gateway.reply
    company.gateway.reply = (200, {"status": "denied", "problem": "wrong_login"})
    assert company(*CHANGES[0], personal=True).status_code == 422
    assert company.people.personal == {}
    company.gateway.reply = done
    company(*CHANGES[0], personal=True)
    company.gateway.reply = (200, {"status": "denied", "reason_code": "source_forbidden"})
    assert company(*CHANGES[-1], personal=True).status_code == 404
    assert len(company.people.personal) == 1  # a draft too old to be found may still be stored
    company.gateway.reply = done
    assert company(*CHANGES[-1], personal=True).status_code == 204
    assert company.people.personal == {}
    company.people.down = True
    asked = len(company.gateway.asked)
    assert company(*CHANGES[0], personal=True).status_code == 503  # not noted, so not sent
    assert len(company.gateway.asked) == asked


def test_the_personal_export_has_the_settings_and_never_a_password(
    company: Company, monkeypatch: pytest.MonkeyPatch
) -> None:
    def export(**more: Any) -> Any:  # without `data:connect`, which the person may have lost
        return company("GET", "/v1/me/export", scopes="threads:read", **more)

    details = {"version": 1, "place": PLACE, "tables": {}}
    row = {"source_id": SOURCE, "title": "Shop", "state": "on", "details": details}
    company.gateway.sources = [row]
    assert export(personal=True).json()["data_sources"] == []
    company(*CHANGES[0], personal=True)
    [found] = export(personal=True).json()["data_sources"]
    assert found["details"]["place"]["host"] == HOST and PASSWORD not in str(found)
    assert export().json()["data_sources"] is None  # the company's are in the company's export
    company.gateway.sources = [{**row, "title": "x" * 100, "details": details}] * 10
    monkeypatch.setattr(api_main.service._settings, "user_data_export_max_bytes", 1000)
    assert export(personal=True).status_code == 413
    company.gateway.sources = None
    company.gateway.reply = DOWN
    assert export(personal=True).status_code == 503
    # Turned off since then: said, not left out in silence.
    monkeypatch.setattr(api_main.data_sources, "_client", None)
    off = export(personal=True).json()
    assert (off["data_sources"], off["data_sources_missing"]) == (None, True)
    assert export().json()["data_sources_missing"] is False


def test_an_id_of_another_form_is_one_that_does_not_exist(company: Company) -> None:
    for source_id in ("acme", "ws_1", f"{SOURCE}0", f"{SOURCE}%0A"):
        response = company("DELETE", f"{ROOT}/{source_id}")
        assert (response.status_code, response.json()["detail"]) == (404, "data_source_not_found")
    assert company.gateway.asked == []


def test_a_gateway_that_fails_is_unavailable(company: Company) -> None:
    for reply in ((503, {"status": "error", "reason_code": "timeout"}), (200, {}), (401, {})):
        company.gateway.reply = reply  # type: ignore[assignment]
        assert company("DELETE", f"{ROOT}/{SOURCE}").status_code == 503


def test_off_means_not_there(
    jwt_api_factory: Callable[..., JwtApi], make_token: Callable[..., str]
) -> None:
    api = jwt_api_factory()
    sent = bearer(make_token("alice", scopes=SCOPES))
    for method, path, body in [*MANAGING, ("GET", ROOT, None)]:
        response = api.client.request(method, path, json=body, headers=sent)
        assert (response.status_code, response.json()["detail"]) == (404, "data_sources_disabled")


def test_the_setting_needs_a_gateway_and_a_login() -> None:
    jwt_settings(**OPTIONS)
    for missing in ({"data_gateway_url": None}, {"auth_mode": "none"}):
        with pytest.raises(ValidationError, match="APP_WORKSPACE_DATA_SOURCES_ENABLED"):
            jwt_settings(**{**OPTIONS, **missing})
