# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""The nine test users and what each token role grants (`APP_AUTH_ROLE_PERMISSIONS`)."""

from spec import ROLES, SOURCE_ID

# data role -> (token role, role in the company workspace)
TOKEN_ROLES = {
    "employee": ("hr-employee", "member"),
    "manager": ("people-manager", "member"),
    "dept_head": ("dept-head", "member"),
    "hr_exec": ("hr-executive", "member"),
    "hr_manager": ("hr-manager", "admin"),
    "payroll": ("payroll-admin", "member"),
    "hrbp": ("hrbp", "member"),
    "chro": ("chro", "owner"),
    "sysadmin": ("system-admin", "admin"),
}
BASE = [
    "agent:invoke",
    "feedback:write",
    "knowledge:read",
    "knowledge:write",
    "threads:delete",
    "threads:read",
    "threads:write",
    "tools:calculator",
    "tools:find_tables",
    "tools:get_document_excerpt",
    "tools:list_knowledge_bases",
    "tools:query_table",
    "tools:search_knowledge",
    "workspaces:manage",
    "workspaces:read",
    "tools:data_ask",
    "tools:data_list_sources",
    "tools:data_query_metric",
    "tools:data_search_semantics",
    f"data:source.{SOURCE_ID}",
]
SHARERS = {"hr_manager", "payroll", "chro"}  # may share the bases they administer


def permissions() -> dict[str, list[str]]:
    return {
        TOKEN_ROLES[n][0]: sorted(
            [*BASE, f"data:role.{SOURCE_ID}.{n}", *(["knowledge:admin"] if n in SHARERS else [])]
        )
        for n in ROLES
    }


def username(persona: str) -> str:
    return f"{ROLES[persona][1].lower()}.{persona.replace('_', '-')}"
