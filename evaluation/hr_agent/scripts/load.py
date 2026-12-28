# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""Creates the client's HR database, its row-level security and the Data Gateway's files.

    python load.py <superuser DSN> <runtime directory>

Follows docs/product_documentation/how-to/data-gateway.md, "Database hardening". It creates only
the database `client_acme_hr` and its own roles, and refuses to run if that database exists.
"""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

import psycopg
import yaml
from dataset import COMPANY, build
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from spec import CAT, FREE, METRICS, PII, RELATIONSHIPS, ROLES, SELF, SOURCE_ID, TABLES

DB = "client_acme_hr"
KIND = {
    "text": "String",
    "integer": "Integer",
    "numeric": "Decimal",
    "date": "Date",
    "boolean": "Boolean",
}
# Short lists of codes the SQL writer may see, never anything about employee relations or leavers.
STORED = (
    "department_name",
    "bu_name",
    "city",
    "employment_status",
    "employment_type",
    "designation",
    "attendance_status",
    "leave_type",
    "request_status",
    "review_cycle",
    "review_status",
    "goal_status",
    "change_type",
    "asset_type",
    "training_status",
    "course",
    "plan",
    "section",
    "proof_status",
    "filing_type",
    "approval_status",
    "status",
)


def create(admin: str, data: dict[str, list[dict]]) -> tuple[dict[str, str], dict[str, list[str]]]:
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB)))
    passwords = {}
    with psycopg.connect(make_conninfo(admin, dbname=DB)) as conn:
        run = conn.execute
        run("CREATE SCHEMA hr; CREATE SCHEMA hr_admin")
        for table, (_, about, key, cols) in TABLES.items():
            body = ", ".join(f"{c} {v[0]}" for c, v in cols.items())
            run(f"CREATE TABLE hr.{table} ({body}, PRIMARY KEY ({', '.join(key)}))")
            run(sql.SQL("COMMENT ON TABLE {} IS {}").format(sql.Identifier("hr", table), about))
            with conn.cursor().copy(f"COPY hr.{table} ({', '.join(cols)}) FROM STDIN") as copy:
                for row in data[table]:
                    copy.write_row([row[c] for c in cols])
        for child, parent, a, b in RELATIONSHIPS:
            run(f"ALTER TABLE hr.{child} ADD FOREIGN KEY ({a}) REFERENCES hr.{parent} ({b})")
        run("REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC")
        run(f"REVOKE ALL ON SCHEMA public FROM PUBLIC; REVOKE CONNECT ON DATABASE {DB} FROM PUBLIC")
        # Who may see what: written by the superuser only, each row visible to its own role only.
        run(
            "CREATE TABLE hr_admin.role_scope (role_name name, domain text, employee_id text, PRIMARY KEY (role_name, domain, employee_id))"
        )
        run(
            "CREATE TABLE hr_admin.role_domain (role_name name, domain text, PRIMARY KEY (role_name, domain))"
        )
        run("CREATE ROLE hr_reader NOLOGIN")
        for name, (_, me, scope, domains, company_pay) in ROLES.items():
            role, login = f"hr_{name}", f"hr_login_{name}"
            passwords[login] = secrets.token_urlsafe(24)
            run(f"CREATE ROLE {role} NOLOGIN IN ROLE hr_reader")
            run(
                sql.SQL("CREATE ROLE {} LOGIN NOINHERIT CONNECTION LIMIT 10 PASSWORD {}").format(
                    sql.Identifier(login), passwords[login]
                )
            )
            run(f"GRANT {role} TO {login}; GRANT CONNECT ON DATABASE {DB} TO {login}")
            run(
                f"ALTER ROLE {login} SET default_transaction_read_only = on; ALTER ROLE {login} SET statement_timeout = '15s'"
            )
            run(
                "INSERT INTO hr_admin.role_scope SELECT %s, unnest(%s::text[]), %s",
                (role, SELF, me),
            )
            run(
                f"INSERT INTO hr_admin.role_scope SELECT %s, d, e.employee_id FROM hr.employees e, unnest(%s::text[]) d WHERE {scope} ON CONFLICT DO NOTHING",
                (role, domains),
            )
            run(
                "INSERT INTO hr_admin.role_domain SELECT %s, unnest(%s::text[])",
                (role, ["org", *(["company_pay"] if company_pay else [])]),
            )
        run(
            "GRANT USAGE ON SCHEMA hr, hr_admin TO hr_reader; GRANT SELECT ON ALL TABLES IN SCHEMA hr_admin TO hr_reader"
        )
        for table, (domain, _, _, cols) in TABLES.items():
            readable = ", ".join(c for c, v in cols.items() if v[1] not in (PII, FREE))
            run(f"GRANT SELECT ({readable}) ON hr.{table} TO hr_reader")
            run(
                f"ALTER TABLE hr.{table} ENABLE ROW LEVEL SECURITY; ALTER TABLE hr.{table} FORCE ROW LEVEL SECURITY"
            )
            rule = (
                f"EXISTS (SELECT 1 FROM hr_admin.role_domain m WHERE m.role_name = current_user AND m.domain = '{domain}')"
                if domain in ("org", "company_pay")
                else f"employee_id IN (SELECT m.employee_id FROM hr_admin.role_scope m WHERE m.role_name = current_user AND m.domain = '{domain}')"
            )
            run(f"CREATE POLICY scope ON hr.{table} FOR SELECT TO hr_reader USING ({rule})")
        for table in ("role_scope", "role_domain"):
            run(
                f"ALTER TABLE hr_admin.{table} ENABLE ROW LEVEL SECURITY; ALTER TABLE hr_admin.{table} FORCE ROW LEVEL SECURITY"
            )
            run(
                f"CREATE POLICY own ON hr_admin.{table} FOR SELECT TO hr_reader USING (role_name = current_user)"
            )
        # Which tables each role reads in full, so an answer from any other says it is partial.
        full_view = {
            f"hr_{name}": [
                f"hr.{table}"
                for table, (domain, *_) in TABLES.items()
                if run(
                    "SELECT EXISTS (SELECT 1 FROM hr_admin.role_domain WHERE role_name = %(r)s AND domain = %(d)s)"
                    " OR (SELECT count(*) FROM hr_admin.role_scope WHERE role_name = %(r)s AND domain = %(d)s)"
                    " = (SELECT count(*) FROM hr.employees)",
                    {"r": f"hr_{name}", "d": domain},
                ).fetchone()[0]
            ]
            for name in ROLES
        }
    with psycopg.connect(make_conninfo(admin, dbname=DB), autocommit=True) as conn:
        conn.execute("ANALYZE")
    return passwords, full_view


def model(data: dict[str, list[dict]]) -> dict:
    datasets, certified, stored = [], [], {}
    for table, (_, about, key, cols) in TABLES.items():
        fields = []
        for c, (kind, tag, text, words) in cols.items():
            if tag in (PII, FREE):
                continue
            field = {"name": c, "expression": {"sql": c}, "datatype": KIND[kind]}
            if kind == "date":
                field["dimension"] = {"is_time": True}
            if text:
                field["description"] = text
            if words:
                field["ai_context"] = {"synonyms": words}
            fields.append(field)
            certified.append(f"{table}.{c}")
            if tag == CAT and c in STORED:
                stored[f"{table}.{c}"] = sorted({r[c] for r in data[table] if r[c]})
        own = [
            {
                "name": n,
                "expression": {"sql": q},
                "datatype": k,
                "description": d,
                "ai_context": {"synonyms": s},
            }
            for n, t, q, k, d, s in METRICS
            if t == table
        ]
        certified += [table, *(f"{table}.{m['name']}" for m in own)]
        datasets.append(
            {
                "name": table,
                "source": f"hr.{table}",
                "primary_key": key,
                "description": about,
                "fields": fields,
                **({"metrics": own} if own else {}),
            }
        )
    return {
        "version": "0.3.0.dev0",
        "name": SOURCE_ID,
        "description": f"HR records of {COMPANY}: people, attendance, leave, pay, performance, training, cases, assets and leavers.",
        "ai_context": {
            "instructions": "Rows are filtered to the employees the caller may see, so counts cover only those. Headcount counts Active employees. "
            "Money is in INR. The current salary has is_current true. The latest payslip month is 2026-11-01 and the latest review cycle is H1-2026. "
            "Attendance and leave rows are for 2026."
        },
        "datasets": datasets,
        "relationships": [
            {"name": f"{a}_to_{b}", "from": a, "to": b, "from_columns": [x], "to_columns": [y]}
            for a, b, x, y in RELATIONSHIPS
        ],
        "nonportable_extensions": [
            {
                "vendor_name": "neuron",
                "data": {
                    "certified_by": "Assessment set-up; data owner to confirm",
                    "authored_at": "2026-12-27",
                    "certified_terms": certified,
                    "stored_values": stored,
                },
            }
        ],
    }


def main() -> None:
    admin, out = sys.argv[1], Path(sys.argv[2])
    data = build()
    passwords, full_view = create(admin, data)
    where = conninfo_to_dict(admin)
    (out / "secrets").mkdir(mode=0o700, exist_ok=True)
    for login, password in passwords.items():
        path = out / "secrets" / f"{SOURCE_ID}__{login}"
        path.touch(0o600)
        path.write_text(password)
    source = {
        "source_id": SOURCE_ID,
        "title": "Core HR",
        "description": f"HR records of {COMPANY}.",
        "roles": {n: f"hr_{n}" for n in ROLES},
        "database": {
            "host": where["host"],
            "port": int(where["port"]),
            "dbname": DB,
            "sslmode": "disable",
        },
        "logins": {f"hr_{n}": f"hr_login_{n}" for n in ROLES},
        "full_view": full_view,
        "asker_column": "hr.employees.employee_id",
        "pii": "deny",
        "egress": "schema_only",
        "tables": {
            f"hr.{t}": {
                c: {"type": v[0], **({"tag": v[1]} if v[1] else {})} for c, v in s[3].items()
            }
            for t, s in TABLES.items()
        },
        "semantic_model": "hr.ossie.yaml",
        "value_scope": {"columns": ["department_id"], "visible_in": "hr.employees"},
    }
    (out / "sources.json").write_text(json.dumps({"sources": [source]}, indent=1))
    (out / "hr.ossie.yaml").write_text(
        yaml.safe_dump(
            json.loads(json.dumps(model(data))), sort_keys=False, width=110, allow_unicode=True
        )
    )
    print({t: len(r) for t, r in data.items()})


if __name__ == "__main__":
    main()
