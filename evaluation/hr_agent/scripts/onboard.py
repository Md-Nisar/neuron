# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""Onboards the client through Neuron's own workflow, then uploads and shares its documents.

    HR_RUN=<runtime directory> python onboard.py

Users and token roles in Keycloak; the company with `persistence.cli workspace create`; members by
invitation link; knowledge bases, uploads and sharing over the API, each as the persona who would
do it. It never writes to Neuron's database. Safe to run again: it creates only what is missing.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import secrets
import shlex
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dataset import COMPANY
from personas import TOKEN_ROLES, username
from spec import ROLES

API, KC = "http://127.0.0.1:8000", "http://localhost:8180"
RUN = Path(os.environ["HR_RUN"]).resolve()
http = httpx.Client(timeout=60, trust_env=False)


def token(persona: str) -> str:
    password = json.loads((RUN / "secrets" / "users.json").read_text())[persona]
    r = http.post(
        f"{KC}/realms/neuron/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "neuron-dev-test",
            "username": username(persona),
            "password": password,
        },
    )
    r.raise_for_status()
    return r.json()["access_token"]


def call(
    method: str, path: str, persona: str, workspace: str | None = None, **kw
) -> httpx.Response:
    headers = {
        "Authorization": f"Bearer {token(persona)}",
        **({"X-Workspace-Id": workspace} if workspace else {}),
        **kw.pop("headers", {}),
    }
    for _ in range(6):
        r = http.request(method, API + path, headers=headers, **kw)
        if r.status_code != 429 or "files" in kw or path.startswith("/v1/agent"):
            break
        time.sleep(min(int(r.headers.get("Retry-After", 10)), 30))  # Neuron's own per-user limit
    return r


def users() -> dict[str, str]:
    """Creates the token roles and test users; returns persona -> subject."""
    store = RUN / "secrets" / "users.json"
    passwords = (
        json.loads(store.read_text())
        if store.exists()
        else {n: secrets.token_urlsafe(18) for n in ROLES}
    )
    store.touch(0o600)
    store.write_text(json.dumps(passwords))
    r = http.post(
        f"{KC}/realms/master/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": "admin",
            "password": "admin-local-only",
        },
    )
    admin, base, subjects = (
        {"Authorization": f"Bearer {r.json()['access_token']}"},
        f"{KC}/admin/realms/neuron",
        {},
    )
    for n, (title, eid, *_) in ROLES.items():
        role = TOKEN_ROLES[n][0]
        http.post(f"{base}/roles", headers=admin, json={"name": role, "description": title})
        r = http.post(
            f"{base}/users",
            headers=admin,
            json={
                "username": username(n),
                "email": f"{username(n)}@acme.invalid",
                "emailVerified": True,
                "enabled": True,
                "firstName": eid,
                "lastName": title,
                "credentials": [{"type": "password", "value": passwords[n], "temporary": False}],
            },
        )
        assert r.status_code in (201, 409), r.text
        uid = http.get(
            f"{base}/users", headers=admin, params={"username": username(n), "exact": "true"}
        ).json()[0]["id"]
        body = http.get(f"{base}/roles/{role}", headers=admin).json()
        http.post(
            f"{base}/users/{uid}/role-mappings/realm", headers=admin, json=[body]
        ).raise_for_status()
        subjects[n] = uid
    employee_ids(admin, base, subjects)
    return subjects


def employee_ids(admin: dict[str, str], base: str, subjects: dict[str, str]) -> None:
    """Puts each user's employee ID in their token. Only an administrator may set it: whoever
    could change their own would be someone else to "my leave balance"."""
    profile = http.get(f"{base}/users/profile", headers=admin).json()
    if not any(a["name"] == "employee_id" for a in profile["attributes"]):
        only = {"view": ["admin"], "edit": ["admin"]}
        profile["attributes"].append({"name": "employee_id", "permissions": only})
        http.put(f"{base}/users/profile", headers=admin, json=profile).raise_for_status()
    for n, uid in subjects.items():
        user = http.get(f"{base}/users/{uid}", headers=admin).json()
        user["attributes"] = {**user.get("attributes", {}), "employee_id": [ROLES[n][1]]}
        http.put(f"{base}/users/{uid}", headers=admin, json=user).raise_for_status()
    mapper = {
        "name": "employee-id-claim",
        "protocol": "openid-connect",
        "protocolMapper": "oidc-usermodel-attribute-mapper",
        "config": {
            "user.attribute": "employee_id",
            "claim.name": "employee_id",
            "jsonType.label": "String",
            "access.token.claim": "true",
        },
    }
    for client in ("neuron-web", "neuron-dev-test"):
        found = http.get(f"{base}/clients", headers=admin, params={"clientId": client}).json()
        r = http.post(
            f"{base}/clients/{found[0]['id']}/protocol-mappers/models", headers=admin, json=mapper
        )
        assert r.status_code in (201, 409), r.text


def company(subjects: dict[str, str]) -> str:
    """Creates the company once, owned by the CHRO, and has everyone join by invitation."""
    mine = lambda p: {
        w["name"]: w["workspace_id"]
        for w in call("GET", "/v1/me/workspaces", p).json()["workspaces"]
    }  # noqa: E731
    if COMPANY not in mine("chro"):
        env = {
            **os.environ,
            **{
                k: v
                for k, v in (
                    shlex.split(x)[1].split("=", 1)
                    for x in (RUN / "setup.env").read_text().split("\nexport ")
                    for x in ["export " + x.removeprefix("export ")]
                )
            },
        }
        subprocess.run(
            [
                sys.executable,
                "-m",
                "neuron_agent.persistence.cli",
                "workspace",
                "create",
                "--name",
                COMPANY,
                "--owner-subject",
                subjects["chro"],
                "--owner-name",
                "EMP3",
            ],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    ws = mine("chro")[COMPANY]
    for n, (_, eid, *_) in ROLES.items():
        if COMPANY not in mine(n):
            role = TOKEN_ROLES[n][1]
            invite = call("POST", "/v1/workspace/invitations", "chro", ws, json={"role": role})
            invite.raise_for_status()
            call(
                "POST",
                "/v1/workspace/invitations/accept",
                n,
                json={"token": invite.json()["token"], "display_name": eid},
            ).raise_for_status()
    return ws


def documents(ws: str) -> None:
    root = RUN / "docs"
    manifest = json.loads((root / "manifest.json").read_text())
    ids = {}
    for folder, base in manifest.items():
        owner = base["owner"]
        found = {
            b["name"]: b["kb_id"]
            for b in call("GET", "/v1/knowledge/bases", owner, ws).json()["bases"]
        }
        if base["name"] not in found:
            r = call(
                "POST",
                "/v1/knowledge/bases",
                owner,
                ws,
                json={"name": base["name"], "processing": "self_hosted", "language": "english"},
            )
            r.raise_for_status()
            found[base["name"]] = r.json()["kb_id"]
        kb = ids[folder] = found[base["name"]]
        if base["readers"]:
            everyone = base["readers"] == "everyone"
            body = {
                "grants": []
                if everyone
                else [{"role": r, "access": "read"} for r in base["readers"]],
                "workspace": "read" if everyone else None,
            }
            call("PUT", f"/v1/knowledge/bases/{kb}/grants", owner, ws, json=body).raise_for_status()
        for d in call(
            "GET", f"/v1/knowledge/bases/{kb}/documents", owner, ws, params={"limit": 100}
        ).json()["documents"]:
            if d["status"] == "failed":  # replaced by the corrected file below
                call(
                    "DELETE", f"/v1/knowledge/documents/{d['doc_id']}", owner, ws
                ).raise_for_status()
    (RUN / "bases.json").write_text(json.dumps({"workspace_id": ws, "bases": ids}))
    waiting = {(f, name) for f, b in manifest.items() for name in b["files"]}
    while waiting:
        full = set()  # uploaders who already have five documents being processed
        for folder, name in sorted(waiting):
            if manifest[folder]["owner"] in full:
                continue
            path = root / folder / name
            r = call(
                "POST",
                f"/v1/knowledge/bases/{ids[folder]}/documents",
                manifest[folder]["owner"],
                ws,
                headers={
                    "Idempotency-Key": hashlib.sha256(name.encode() + path.read_bytes()).hexdigest()
                },
                files={
                    "file": (
                        name,
                        path.read_bytes(),
                        mimetypes.guess_type(name)[0] or "application/octet-stream",
                    )
                },
            )
            if r.status_code == 429:
                full.add(manifest[folder]["owner"])
                continue
            if r.status_code >= 400:
                print("REFUSED", folder, name, r.status_code, r.text[:200])
            waiting.discard((folder, name))
        time.sleep(3)


def wait_until_ready(ws: str) -> None:
    """Waits until every company document is indexed or has failed, and names the failures."""
    state = json.loads((RUN / "bases.json").read_text())["bases"]
    manifest = json.loads((RUN / "docs" / "manifest.json").read_text())
    while True:
        status = {
            f"{folder}/{d['title']}": d["status"]
            for folder, kb in state.items()
            for d in call(
                "GET",
                f"/v1/knowledge/bases/{kb}/documents",
                manifest[folder]["owner"],
                ws,
                params={"limit": 100},
            ).json()["documents"]
        }
        ready = sum(s == "ready" for s in status.values())
        failed = [t for t, s in status.items() if s == "failed"]
        if ready + len(failed) == len(status):
            print("documents ready", ready, "failed", failed, flush=True)
            return
        time.sleep(15)


def personal_policies() -> None:
    """The CHRO's own copy of three policies: connected data answers only in a personal workspace,
    so the questions that need a policy and the database together are asked there."""
    name = "Policies for data questions"
    found = {
        b["name"]: b["kb_id"] for b in call("GET", "/v1/knowledge/bases", "chro").json()["bases"]
    }
    if name not in found:
        r = call(
            "POST",
            "/v1/knowledge/bases",
            "chro",
            json={"name": name, "processing": "self_hosted", "language": "english"},
        )
        r.raise_for_status()
        found[name] = r.json()["kb_id"]
    for file in (
        "workforce-standards-2026.md",
        "leave-and-attendance-policy-2026.pdf",
        "learning-and-development-policy-2026.docx",
    ):
        path = RUN / "docs" / "policies" / file
        call(
            "POST",
            f"/v1/knowledge/bases/{found[name]}/documents",
            "chro",
            headers={
                "Idempotency-Key": hashlib.sha256(
                    b"personal" + file.encode() + path.read_bytes()
                ).hexdigest()
            },
            files={
                "file": (
                    file,
                    path.read_bytes(),
                    mimetypes.guess_type(file)[0] or "application/octet-stream",
                )
            },
        ).raise_for_status()


def main() -> None:
    subjects = users()
    ws = company(subjects)
    print(
        "company",
        ws,
        "members",
        len(call("GET", "/v1/workspace/members", "chro", ws).json()["members"]),
        flush=True,
    )
    documents(ws)
    personal_policies()
    print("uploads queued", flush=True)
    wait_until_ready(ws)


if __name__ == "__main__":
    main()
