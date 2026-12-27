# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""Adds the four registers the demo needs to the company's "HR Operations" knowledge base.

    HR_RUN=<runtime directory> python registers.py      (after setup.sh up; needs openpyxl)

They hold the same records as the HR database, which a company workspace cannot query (ADR 0023).
"""

import io
import json
import sys
import time
from collections import Counter
from pathlib import Path

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from dataset import build  # noqa: E402
from onboard import RUN, call  # noqa: E402

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def registers() -> dict[str, tuple[str, list[list]]]:
    data = build()
    people = {p["employee_id"]: p for p in data["employees"]}
    names = {d["department_id"]: d["department_name"] for d in data["departments"]}
    units = {b["bu_id"]: b["bu_name"] for b in data["business_units"]}
    active = Counter(
        p["department_id"] for p in people.values() if p["employment_status"] == "Active"
    )
    hours: Counter = Counter()
    for o in data["overtime"]:
        if o["approval_status"] == "Approved" and o["work_date"].year == 2026:
            department = names[people[o["employee_id"]]["department_id"]]
            hours[department, f"{o['work_date']:%Y-%m}"] += o["hours"]
    return {
        "headcount-and-budget-2026.xlsx": (
            "Headcount",
            [
                ["Department", "Business unit", "Active headcount", "Budgeted headcount"],
                *[
                    [
                        d["department_name"],
                        units[d["bu_id"]],
                        active[d["department_id"]],
                        d["budgeted_headcount"],
                    ]
                    for d in data["departments"]
                ],
            ],
        ),
        "leavers-register-2026.xlsx": (
            "Leavers",
            [
                [
                    "Employee ID",
                    "Department",
                    "Last working day",
                    "Exit type",
                    "Reason",
                    "Regretted",
                    "Clearance",
                    "Settlement paid on",
                ],
                *[
                    [
                        e["employee_id"],
                        names[people[e["employee_id"]]["department_id"]],
                        e["last_working_day"],
                        e["exit_type"],
                        e["exit_reason"],
                        "Yes" if e["regretted"] else "No",
                        e["clearance_status"],
                        e["settlement_paid_on"],
                    ]
                    for e in data["exits"]
                ],
            ],
        ),
        "overtime-summary-2026.xlsx": (
            "Overtime",
            [
                ["Department", "Month", "Approved overtime hours"],
                *[[d, m, float(h)] for (d, m), h in sorted(hours.items())],
            ],
        ),
        "open-positions-2026.xlsx": (
            "Positions",
            [
                ["Requisition", "Department", "Designation", "Opened on", "Filled on", "Status"],
                *[
                    [
                        p["requisition_id"],
                        names[p["department_id"]],
                        p["designation"],
                        p["opened_on"],
                        p["filled_on"],
                        p["status"],
                    ]
                    for p in data["open_positions"]
                ],
            ],
        ),
    }


def main() -> None:
    state = json.loads((RUN / "bases.json").read_text())
    ws, documents = (
        state["workspace_id"],
        f"/v1/knowledge/bases/{state['bases']['operations']}/documents",
    )
    for name, (sheet, rows) in registers().items():
        book, file = Workbook(), io.BytesIO()
        book.active.title = sheet
        for row in rows:
            book.active.append(row)
        book.save(file)
        call(
            "POST",
            documents,
            "hr_manager",
            ws,
            headers={"Idempotency-Key": f"demo-{name}"},
            files={"file": (name, file.getvalue(), XLSX)},
        ).raise_for_status()
    while True:
        found = call("GET", documents, "hr_manager", ws, params={"limit": 100}).json()["documents"]
        status = {d["title"]: d["status"] for d in found}
        if not {"queued", "parsing", "embedding"} & set(status.values()):
            print(status)
            return
        time.sleep(5)


if __name__ == "__main__":
    main()
