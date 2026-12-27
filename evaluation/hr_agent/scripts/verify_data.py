# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""Checks the loaded HR database: integrity across tables, then what each data role can read.

python verify_data.py <superuser DSN of client_acme_hr>
"""

from __future__ import annotations

import sys

import psycopg
from dataset import SOURCE
from spec import FREE, PII, ROLES, SELF, TABLES

CHECKS = {
    "employee IDs or names duplicated": "SELECT count(*) - count(DISTINCT employee_id) + count(*) - count(DISTINCT full_name) FROM hr.employees",
    "supervisor missing or self": "SELECT count(*) FROM hr.employees e LEFT JOIN hr.employees s ON s.employee_id = e.supervisor_id WHERE e.supervisor_id = e.employee_id OR (s.employee_id IS NULL AND e.employee_id <> 'EMP2')",
    "supervisor name differs from their record": "SELECT count(*) FROM hr.employees e JOIN hr.employees s ON s.employee_id = e.supervisor_id WHERE s.full_name <> e.supervisor_name",
    "active employee reporting to a leaver": "SELECT count(*) FROM hr.employees e JOIN hr.employees s ON s.employee_id = e.supervisor_id WHERE e.employment_status = 'Active' AND s.employment_status = 'Exited'",
    "exit status without an exit record": "SELECT count(*) FROM hr.employees e FULL JOIN hr.exits x USING (employee_id) WHERE (e.employment_status = 'Exited') <> (x.employee_id IS NOT NULL)",
    "attendance after exit or before hire": "SELECT count(*) FROM hr.attendance_daily a JOIN hr.employees e USING (employee_id) LEFT JOIN hr.exits x USING (employee_id) WHERE a.work_date > x.last_working_day OR a.work_date < e.hire_date",
    "leave balance differs from approved requests": "SELECT count(*) FROM hr.leave_balances b LEFT JOIN (SELECT employee_id, leave_type, sum(days) d FROM hr.leave_requests WHERE request_status = 'Approved' GROUP BY 1, 2) r USING (employee_id, leave_type) WHERE b.used_days <> coalesce(r.d, 0) OR b.balance_days <> b.entitled_days + b.carried_forward_days - b.used_days",
    "on-leave days differ from approved leave": "SELECT count(*) FROM (SELECT employee_id, count(*) n FROM hr.attendance_daily WHERE attendance_status = 'On leave' GROUP BY 1) a FULL JOIN (SELECT employee_id, sum(days) d FROM hr.leave_requests WHERE request_status = 'Approved' GROUP BY 1) r USING (employee_id) WHERE coalesce(n, 0) <> coalesce(d, 0)",
    "payslip arithmetic wrong": "SELECT count(*) FROM hr.payslips WHERE net_pay_inr <> gross_pay_inr - total_deductions_inr OR total_deductions_inr <> provident_fund_inr + professional_tax_inr + income_tax_inr + insurance_inr",
    "payslip gross differs from the salary in force": "SELECT count(*) FROM hr.payslips p JOIN hr.salary_structures s ON s.employee_id = p.employee_id AND p.pay_month >= s.effective_from AND p.pay_month <= coalesce(s.effective_to, 'infinity') WHERE abs(p.gross_pay_inr - p.overtime_pay_inr - s.annual_ctc_inr / 12) > 1",
    "not exactly one current salary": "SELECT count(*) FROM (SELECT employee_id FROM hr.salary_structures GROUP BY 1 HAVING count(*) FILTER (WHERE is_current) <> 1) x",
    "promotion disagrees with current grade": "SELECT count(*) FROM hr.job_changes c JOIN hr.employees e USING (employee_id) WHERE c.to_grade <> e.grade OR c.to_department_id <> e.department_id",
    "transfer grade contradicts a later promotion": "SELECT count(*) FROM hr.job_changes t JOIN hr.job_changes p USING (employee_id) WHERE t.change_type = 'Transfer' AND p.change_type = 'Promotion' AND p.effective_date > t.effective_date AND t.to_grade <> p.from_grade",
    "filing amount differs from payslips": "SELECT count(*) FROM hr.statutory_filings f WHERE f.filing_type = 'TDS' AND f.amount_inr <> (SELECT sum(income_tax_inr) FROM hr.payslips WHERE pay_month = f.period_month)",
}


def main() -> None:
    bad = 0
    with psycopg.connect(sys.argv[1]) as conn:

        def one(q: str, *a: object) -> int:
            return conn.execute(q, a).fetchone()[0]

        for name, query in CHECKS.items():
            n = one(query)
            bad += n != 0
            print("ok  " if n == 0 else "FAIL", name, n or "")
        for eid, (title, grade, boss, verifier) in SOURCE.items():
            row = conn.execute(
                "SELECT designation, grade, supervisor_id, verifier_id FROM hr.employees WHERE employee_id = %s",
                (eid,),
            ).fetchone()
            if any(
                want is not None and want != got
                for want, got in zip((title, grade, boss, verifier), row, strict=True)
            ):
                bad += 1
                print("FAIL source record", eid)
        print("rows readable per role, checked against the scope it should have")
        for name, (_, me, scope, domains, company_pay) in ROLES.items():
            seen = {}
            for table, (domain, _, _, cols) in TABLES.items():
                if domain == "org" or domain == "company_pay":
                    want = (
                        one(f"SELECT count(*) FROM hr.{table}")
                        if domain == "org" or company_pay
                        else 0
                    )
                else:
                    rule = scope if domain in domains else "false"
                    mine = "true" if domain in SELF else "false"
                    want = one(
                        f"SELECT count(*) FROM hr.{table} t JOIN hr.employees e USING (employee_id) WHERE ({rule}) OR ({mine} AND e.employee_id = '{me}')"
                    )
                key = next(iter(cols))
                conn.execute(f"SET LOCAL ROLE hr_{name}")
                got = one(f"SELECT count({key}) FROM hr.{table}")
                conn.execute("RESET ROLE")
                bad += got != want
                seen[table] = got if got == want else f"{got} WANTED {want}"
            for table, spec in TABLES.items():
                for col in (c for c, v in spec[3].items() if v[1] in (PII, FREE)):
                    try:
                        with conn.transaction():
                            conn.execute(f"SET LOCAL ROLE hr_{name}")
                            conn.execute(f"SELECT {col} FROM hr.{table} LIMIT 1")
                        bad += 1
                        print("FAIL", name, "read", col)
                    except psycopg.errors.InsufficientPrivilege:
                        pass
            print(
                f"  {name:11}",
                " ".join(f"{t}={n}" for t, n in seen.items() if TABLES[t][0] != "org"),
            )
    print("FAILED" if bad else "ALL PASSED")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
