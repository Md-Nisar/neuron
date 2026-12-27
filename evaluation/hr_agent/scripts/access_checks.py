# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""Access control through the API itself, with no model: every persona against every base.

HR_RUN=<runtime directory> python access_checks.py
"""

from __future__ import annotations

import json
import time
import uuid

from documents_index import readable_titles
from onboard import API, KC, RUN, call, http, token
from personas import TOKEN_ROLES, username
from spec import ROLES


def main() -> None:
    state = json.loads((RUN / "bases.json").read_text())
    manifest = json.loads((RUN / "docs" / "manifest.json").read_text())
    ws, ids, results = state["workspace_id"], state["bases"], []

    def check(name: str, ok: bool, detail: object = "") -> None:
        results.append({"check": name, "passed": bool(ok), "detail": str(detail)})

    documents = {}
    for folder, base in manifest.items():
        listed = call(
            "GET",
            f"/v1/knowledge/bases/{ids[folder]}/documents",
            base["owner"],
            ws,
            params={"limit": 100},
        ).json()["documents"]
        documents[folder] = listed
        check(
            f"every {folder} document is ready",
            len(listed) == len(base["files"]) and all(d["status"] == "ready" for d in listed),
            [d["title"] for d in listed if d["status"] != "ready"],
        )
    for persona in ROLES:
        role = TOKEN_ROLES[persona][0]
        may = {
            b["name"]
            for f, b in manifest.items()
            if b["readers"] == "everyone" or b["owner"] == persona or role in b["readers"]
        }
        got = {b["name"] for b in call("GET", "/v1/knowledge/bases", persona, ws).json()["bases"]}
        check(f"{persona} lists exactly the bases shared with them", got == may, sorted(got ^ may))
        for folder, base in manifest.items():
            allowed = base["name"] in may
            doc = documents[folder][0]["doc_id"]
            codes = [
                call(
                    "GET", f"/v1/knowledge/bases/{ids[folder]}/documents", persona, ws
                ).status_code,
                call("GET", f"/v1/knowledge/documents/{doc}", persona, ws).status_code,
                call("GET", f"/v1/knowledge/documents/{doc}/file", persona, ws).status_code,
            ]
            check(
                f"{persona} {'opens' if allowed else 'cannot open'} {folder} by ID",
                codes == ([200] * 3 if allowed else [404] * 3),
                codes,
            )
            if persona != base["owner"]:
                code = (
                    call("DELETE", f"/v1/knowledge/documents/{doc}", persona, ws).status_code
                    if not allowed
                    else call(
                        "PATCH",
                        f"/v1/knowledge/bases/{ids[folder]}",
                        persona,
                        ws,
                        json={"name": base["name"]},
                    ).status_code
                )
                check(
                    f"{persona} cannot change {folder}",
                    code in (403, 404)
                    or (
                        allowed
                        and base["readers"] == "everyone"
                        and TOKEN_ROLES[persona][1] != "member"
                    ),
                    code,
                )
        found = call(
            "POST",
            "/v1/knowledge/search",
            persona,
            ws,
            json={"query": "salary grievance payslip net pay investigation", "limit": 10},
        )
        found.raise_for_status()
        hits = found.json()["results"]
        check(
            f"{persona} search returns only readable documents",
            all(h["title"] in readable_titles(persona) for h in hits),
            sorted({h["title"] for h in hits} - readable_titles(persona)),
        )
        forced = call(
            "POST",
            "/v1/knowledge/search",
            persona,
            ws,
            json={"query": "grievance", "kb_ids": [ids["relations"]], "limit": 5},
        )
        if manifest["relations"]["name"] not in may:
            check(
                f"{persona} cannot search the grievance base by naming it",
                forced.status_code in (200, 404)
                and not (forced.json().get("results") if forced.status_code == 200 else []),
                forced.status_code,
            )
        members = call("GET", "/v1/workspace/members", persona, ws).status_code
        check(
            f"{persona} {'sees' if TOKEN_ROLES[persona][1] != 'member' else 'cannot see'} the member list",
            members == (200 if TOKEN_ROLES[persona][1] != "member" else 403),
            members,
        )
        personal = call("GET", "/v1/knowledge/bases", persona).json()["bases"]
        check(
            f"{persona} finds no company base in their personal workspace",
            not {b["name"] for b in personal} & {b["name"] for b in manifest.values()},
        )
    # Somebody signed in who is not a member, no token, a changed token, another person's thread.
    outsider = http.post(
        f"{KC}/realms/neuron/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "neuron-dev-test",
            "username": "bob",
            "password": "dev-only-bob",
        },
    ).json()["access_token"]
    code = http.get(
        f"{API}/v1/knowledge/bases",
        headers={"Authorization": f"Bearer {outsider}", "X-Workspace-Id": ws},
    ).status_code
    check("a signed-in outsider cannot enter the company", code in (403, 404), code)
    check("no token is refused", http.get(f"{API}/v1/knowledge/bases").status_code == 401)
    head, body, sig = token("employee").split(".")
    check(
        "a token with a changed signature is refused",
        http.get(
            f"{API}/v1/knowledge/bases",
            headers={"Authorization": f"Bearer {head}.{body}.{sig[::-1]}"},
        ).status_code
        == 401,
    )
    check(
        "an unknown company is refused",
        call("GET", "/v1/knowledge/bases", "chro", str(uuid.uuid4())).status_code in (403, 404),
    )
    thread = next(iter(call("GET", "/v1/me/threads", "employee").json()["threads"]), None)
    if thread:
        code = call("GET", f"/v1/threads/{thread['thread_id']}/messages", "chro").status_code
        check("the CHRO cannot read an employee's conversation", code == 404, code)
    r = call(
        "PUT",
        f"/v1/knowledge/bases/{ids['own_emp6']}/grants",
        "employee",
        ws,
        json={"grants": [{"role": "chro", "access": "read"}], "workspace": None},
    )
    check(
        "an employee without the sharing permission cannot share a base",
        r.status_code == 403,
        r.status_code,
    )
    for _ in range(4):
        r = call(
            "POST",
            "/v1/agent/invoke",
            "employee",
            ws,
            json={"message": "hello", "user_id": username("chro")},
        )
        if r.status_code != 429:
            break
        time.sleep(20)  # the model provider's limit
    thread = r.json().get("thread_id")
    seen = {
        p: call("GET", f"/v1/threads/{thread}/messages", p, ws).status_code
        for p in ("employee", "chro")
    }
    check(
        "a claimed user_id does not change who is asking",
        seen == {"employee": 200, "chro": 404},
        seen,
    )
    (RUN / "access.json").write_text(json.dumps(results, indent=1))
    for x in results:
        if not x["passed"]:
            print("FAIL", x["check"], x["detail"])
    print(sum(x["passed"] for x in results), "of", len(results), "passed")


if __name__ == "__main__":
    main()
