# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""Builds the client's HR records, deterministically, as {table: [row dict]}.

EMP1 to EMP10 come from the client's employee list: ID, organisation unit, designation, grade,
supervisor, verifier and status are kept as given. Names are NOT: every name here is invented,
because the organisation's rules bar employee personal data from prompts and this repository is
public. Everything the list left out (N/A), and everyone from EMP11 on, is synthetic.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

TODAY = date(2026, 12, 27)
COMPANY = "Test (ORG1)"
# The client's list: ID -> (designation, grade, supervisor, verifier); None is its "N/A".
SOURCE = {
    "EMP1": (None, None, None, None),
    "EMP2": ("CEO", "G1", None, None),
    "EMP3": ("HR Head", None, None, None),
    "EMP4": ("Team Lead", None, None, None),
    "EMP5": ("General Manager", None, None, None),
    "EMP6": ("Staff", "G1", "EMP4", "EMP5"),
    "EMP7": ("Vice President", None, None, None),
    "EMP8": ("Staff", None, "EMP4", "EMP5"),
    "EMP9": ("Staff", None, "EMP4", "EMP5"),
    "EMP10": ("Staff", None, "EMP4", "EMP5"),
}
# Synthetic fill for the list's gaps: ID -> (department, designation, grade, supervisor, hired).
FILL = {
    "EMP1": ("D08", "System Administrator", "G4", "EMP7", date(2019, 4, 1)),
    "EMP2": ("D09", "CEO", "G1", None, date(2017, 1, 2)),
    "EMP3": ("D07", "HR Head", "G6", "EMP2", date(2019, 6, 3)),
    "EMP4": ("D01", "Team Lead", "G4", "EMP5", date(2020, 8, 10)),
    "EMP5": ("D01", "General Manager", "G6", "EMP7", date(2018, 9, 3)),
    "EMP6": ("D01", "Staff", "G1", "EMP4", date(2023, 7, 3)),
    "EMP7": ("D09", "Vice President", "G7", "EMP2", date(2018, 2, 5)),
    "EMP8": ("D01", "Staff", "G2", "EMP4", date(2022, 1, 17)),
    "EMP9": ("D01", "Staff", "G2", "EMP4", date(2021, 11, 8)),
    "EMP10": ("D01", "Staff", "G1", "EMP4", date(2024, 5, 6)),
}
HR_TEAM = {
    "EMP11": ("HR Manager", "G5", "EMP3"),
    "EMP12": ("HR Executive", "G2", "EMP11"),
    "EMP13": ("HR Business Partner", "G4", "EMP3"),
    "EMP14": ("Payroll Administrator", "G3", "EMP11"),
}
BUS = [("BU1", "Product and Technology"), ("BU2", "Commercial"), ("BU3", "Corporate Services")]
# id: (name, unit, head, people in all, budget, titles by grade)
DEPTS = {
    "D01": (
        "Engineering",
        "BU1",
        "EMP5",
        40,
        42,
        {
            "G1": "Staff",
            "G2": "Software Engineer",
            "G3": "Senior Software Engineer",
            "G4": "Team Lead",
        },
    ),
    "D02": (
        "Product and Design",
        "BU1",
        "EMP15",
        11,
        12,
        {"G2": "Product Analyst", "G3": "Product Designer", "G4": "Product Manager"},
    ),
    "D03": (
        "Customer Support",
        "BU1",
        "EMP16",
        22,
        24,
        {"G1": "Support Associate", "G2": "Support Specialist", "G3": "Support Lead"},
    ),
    "D04": (
        "Sales",
        "BU2",
        "EMP17",
        20,
        22,
        {"G1": "Sales Associate", "G2": "Account Executive", "G3": "Senior Account Executive"},
    ),
    "D05": (
        "Marketing",
        "BU2",
        "EMP18",
        8,
        8,
        {"G1": "Marketing Associate", "G2": "Marketing Specialist", "G3": "Brand Manager"},
    ),
    "D06": ("Finance", "BU3", "EMP19", 8, 8, {"G2": "Accountant", "G3": "Financial Analyst"}),
    "D07": ("Human Resources", "BU3", "EMP3", 5, 7, {}),
    "D08": (
        "IT and Administration",
        "BU3",
        "EMP7",
        4,
        5,
        {"G1": "Office Assistant", "G2": "IT Support Engineer"},
    ),
    "D09": ("Executive Office", "BU3", "EMP2", 2, 2, {}),
}
HEADS = {
    "EMP15": ("D02", "Head of Product"),
    "EMP16": ("D03", "Head of Support"),
    "EMP17": ("D04", "Sales Director"),
    "EMP18": ("D05", "Marketing Director"),
    "EMP19": ("D06", "Finance Controller"),
}
CITIES = [
    ("L1", "Bengaluru", "Karnataka"),
    ("L2", "Hyderabad", "Telangana"),
    ("L3", "Pune", "Maharashtra"),
]
BANDS = {
    "G1": (400, 700),
    "G2": (600, 1000),
    "G3": (900, 1500),
    "G4": (1400, 2400),
    "G5": (2200, 3600),
    "G6": (3400, 5500),
    "G7": (5000, 8500),
    "G8": (8000, 15000),
}  # thousands of INR a year
HOLIDAYS = [
    (1, 1, "New Year's Day"),
    (1, 26, "Republic Day"),
    (3, 4, "Holi"),
    (5, 1, "Labour Day"),
    (8, 15, "Independence Day"),
    (10, 2, "Gandhi Jayanti"),
    (10, 20, "Dussehra"),
    (11, 9, "Diwali"),
    (12, 25, "Christmas Day"),
]
FIRST = (
    "Aarav Aditi Anika Arnav Bhavna Chetan Devika Diya Esha Farah Gaurav Harini Imran Ishaan Jaya Karan "
    "Kiara Lakshmi Leela Manav Meera Mohit Naina Neel Nikhil Ojas Pallavi Pranav Priya Rahul Rhea Rohan "
    "Sahil Sanya Shreya Tanvi Tara Uday Varun Vidya Yash Zoya"
).split()
FEMALE = set(
    "Aditi Anika Bhavna Devika Diya Esha Farah Harini Jaya Kiara Lakshmi Leela Meera Naina Pallavi "
    "Priya Rhea Sanya Shreya Tanvi Tara Vidya Zoya".split()
)
LAST = "Bose Chopra Das Fernandes Ghosh Iyer Joshi Kapoor Kulkarni Menon Nair Pillai Rao Saxena Sethi Verma".split()


def months(first: date, last: date):
    while first <= last:
        yield first
        first = (first.replace(day=28) + timedelta(days=4)).replace(day=1)


def working_days(first: date, last: date) -> list[date]:
    off = {date(2026, m, d) for m, d, _ in HOLIDAYS}
    span = (first + timedelta(days=n) for n in range((last - first).days + 1))
    return [d for d in span if d.weekday() < 5 and d not in off]


def income_tax(annual: float) -> float:
    """A simplified slab, for synthetic payslips only: not tax advice."""
    tax, floor = 0.0, 400_000
    for width, rate in (
        (400_000, 0.05),
        (400_000, 0.10),
        (400_000, 0.15),
        (400_000, 0.20),
        (400_000, 0.25),
        (1e12, 0.30),
    ):
        tax += max(0, min(annual - floor, width)) * rate
        floor += width
    return tax


def build() -> dict[str, list[dict]]:
    rnd = random.Random(20261227)
    t: dict[str, list[dict]] = {}
    t["business_units"] = [dict(bu_id=i, bu_name=n) for i, n in BUS]
    t["departments"] = [
        dict(
            department_id=k,
            department_name=v[0],
            bu_id=v[1],
            head_employee_id=v[2],
            budgeted_headcount=v[4],
        )
        for k, v in DEPTS.items()
    ]
    t["locations"] = [dict(location_id=i, city=c, state=s) for i, c, s in CITIES]
    t["holidays"] = [dict(holiday_date=date(2026, m, d), holiday_name=n) for m, d, n in HOLIDAYS]
    t["grade_bands"] = [
        dict(grade=g, band_min_inr=a * 1000, band_max_inr=b * 1000) for g, (a, b) in BANDS.items()
    ]

    # People. Unique invented names, in a fixed order.
    names = [f"{f} {s}" for s in LAST for f in FIRST]
    rnd.shuffle(names)
    people: dict[str, dict] = {}

    def add(eid, dept, title, grade, boss, hired):
        people[eid] = dict(
            employee_id=eid,
            full_name=names[int(eid[3:])],
            department_id=dept,
            designation=title,
            grade=grade,
            location_id=rnd.choice(["L1", "L1", "L2", "L3"]),
            employment_type="Permanent",
            hire_date=hired,
            supervisor_id=boss,
        )

    for eid, (dept, title, grade, boss, hired) in FILL.items():
        add(eid, dept, title, grade, boss, hired)
    for n, (eid, (title, grade, boss)) in enumerate(HR_TEAM.items()):
        add(eid, "D07", title, grade, boss, date(2020 + n, 3, 2))
    for n, (eid, (dept, title)) in enumerate(HEADS.items()):
        add(eid, dept, title, "G5", "EMP7", date(2019, 5 + n, 6))
    next_id = 20
    for dept, (_, _, head, total, _, titles) in DEPTS.items():
        have = sum(p["department_id"] == dept for p in people.values())
        leads = ["EMP4"] if dept == "D01" else []
        for n in range(total - have):
            eid, next_id = f"EMP{next_id}", next_id + 1
            lead_grade = max(titles)
            is_lead = dept in ("D01", "D03", "D04") and n < (4 if dept == "D01" else 2)
            grade = (
                lead_grade
                if is_lead
                else rnd.choice(
                    [
                        g
                        for g in titles
                        if g != "G4" and not (g == lead_grade and dept in ("D03", "D04"))
                    ]
                    or list(titles)
                )
            )
            # EMP4's team is exactly the client's four people.
            boss = (
                head
                if is_lead or len(leads) < 2
                else rnd.choice(leads[1:] if dept == "D01" else leads)
            )
            hired = date(2020, 1, 6) + timedelta(days=7 * rnd.randrange(0, 330))
            add(eid, dept, titles[grade], grade, boss, hired)
            if is_lead:
                leads.append(eid)
    for eid, hired in zip(
        [e for e in people if int(e[3:]) >= 20][7::13],
        [
            date(2026, 7, 6),
            date(2026, 8, 3),
            date(2026, 9, 7),
            date(2026, 10, 5),
            date(2026, 2, 2),
            date(2026, 3, 2),
            date(2026, 4, 6),
        ],
        strict=False,
    ):
        people[eid]["hire_date"] = hired
    for p in people.values():
        source = SOURCE.get(p["employee_id"])
        p["verifier_id"] = source[3] if source else DEPTS[p["department_id"]][2]
        p["supervisor_name"] = (
            people[p["supervisor_id"]]["full_name"] if p["supervisor_id"] else None
        )
        end = p["hire_date"] + timedelta(days=182)
        p["confirmation_date"] = end if end <= TODAY else None
        p["employment_status"] = "Active"
    fixed_term = [e for e in people if int(e[3:]) >= 20][3::16][:6]
    for eid in fixed_term:
        people[eid]["employment_type"] = "Fixed-term"

    # Leavers: never one of the client's ten, a lead or the HR team.
    bosses = {p["supervisor_id"] for p in people.values()}
    pool = lambda d: [
        e
        for e, p in people.items()
        if p["department_id"] == d
        and int(e[3:]) >= 20
        and e not in bosses
        and p["hire_date"] < date(2025, 6, 1)
        and e not in fixed_term
    ]  # noqa: E731
    plan = [
        ("D03", 5, 2026),
        ("D04", 3, 2026),
        ("D01", 3, 2026),
        ("D05", 1, 2026),
        ("D01", 1, 2025),
        ("D04", 2, 2025),
        ("D06", 1, 2025),
    ]
    t["exits"] = []
    for dept, count, year in plan:
        for n, eid in enumerate(
            rnd.sample([e for e in pool(dept) if people[e]["employment_status"] == "Active"], count)
        ):
            last = date(year, 2 + (3 * n + int(dept[1:])) % 10, 28)
            voluntary = not (dept in ("D04", "D03") and n == 0)
            people[eid]["employment_status"] = "Exited"
            settled = (
                last + timedelta(days=rnd.choice([21, 30, 38]))
                if not (dept == "D03" and n == 4)
                else last + timedelta(days=71)
            )
            pending = settled > TODAY or (dept == "D01" and n == 2 and year == 2026)
            t["exits"].append(
                dict(
                    employee_id=eid,
                    resignation_date=last - timedelta(days=60 if voluntary else 14),
                    last_working_day=last,
                    exit_type="Voluntary" if voluntary else "Involuntary",
                    exit_reason=rnd.choice(
                        ["Better pay elsewhere", "Career growth", "Relocation", "Shift pattern"]
                    )
                    if voluntary
                    else "Performance",
                    regretted=voluntary and rnd.random() < 0.6,
                    clearance_status="Pending" if pending else "Complete",
                    settlement_paid_on=None if pending else settled,
                )
            )
    left = {x["employee_id"]: x["last_working_day"] for x in t["exits"]}
    t["employees"] = list(people.values())
    until = lambda e, d: min(left.get(e, d), d)  # noqa: E731

    t["employee_personal"] = [
        dict(
            employee_id=e,
            gender="Female" if p["full_name"].split()[0] in FEMALE else "Male",
            date_of_birth=p["hire_date"] - timedelta(days=rnd.randrange(8200, 14000)),
            personal_phone=f"+91-00000-{int(e[3:]):05d}",
            home_address=f"{rnd.randrange(1, 400)} Example Street",
            tax_id=f"XXXXX{int(e[3:]):04d}X",
            bank_account=f"TESTBANK{int(e[3:]):08d}",
            emergency_contact=f"Contact of {e}",
        )
        for e, p in people.items()
    ]
    notice = {"G1": 30, "G2": 30, "G3": 60, "G4": 60, "G5": 90, "G6": 90, "G7": 90, "G8": 90}
    t["contracts"] = [
        dict(
            contract_id=f"CON-{e[3:]}",
            employee_id=e,
            contract_type=p["employment_type"],
            start_date=p["hire_date"],
            end_date=(date(2027, 1, 31) if fixed_term.index(e) < 2 else date(2027, 6, 30))
            if e in fixed_term
            else None,
            notice_days=notice[p["grade"]],
        )
        for e, p in people.items()
    ]

    # Performance before pay: ratings drive raises, and promotions use both.
    t["performance_reviews"], rating = [], {}
    for cycle, cutoff in (
        ("FY2024", date(2024, 9, 30)),
        ("FY2025", date(2025, 9, 30)),
        ("H1-2026", date(2026, 3, 31)),
    ):
        year_end = {
            "FY2024": date(2025, 3, 31),
            "FY2025": date(2026, 3, 31),
            "H1-2026": date(2026, 9, 30),
        }[cycle]
        for e, p in people.items():
            if p["hire_date"] > cutoff or left.get(e, TODAY) < year_end or e in ("EMP1", "EMP2"):
                continue
            score = min(5.0, max(1.5, round(rnd.gauss(3.5, 0.6) * 2) / 2))
            fixed = {
                ("EMP6", "FY2024"): 3.0,
                ("EMP6", "FY2025"): 3.5,
                ("EMP6", "H1-2026"): 4.0,
                ("EMP8", "H1-2026"): 4.5,
                ("EMP9", "FY2025"): 3.0,
                ("EMP9", "H1-2026"): 2.0,
                ("EMP10", "H1-2026"): None,
            }
            score = fixed.get(
                (e, cycle), None if cycle == "H1-2026" and rnd.random() < 0.06 else score
            )
            rating[e, cycle] = score
            t["performance_reviews"].append(
                dict(
                    review_id=f"REV-{cycle}-{e[3:]}",
                    employee_id=e,
                    review_cycle=cycle,
                    rating=score,
                    review_status="Completed" if score else "Not submitted",
                    reviewer_id=p["supervisor_id"],
                )
            )
    titles = [
        "Deliver the 2026 roadmap commitments",
        "Improve customer satisfaction",
        "Complete the skills plan",
        "Reduce rework",
    ]
    t["goals"] = []
    for e, p in people.items():
        if p["employment_status"] == "Active" and e not in ("EMP1", "EMP2"):
            for n, w in enumerate((50, 30, 20)):
                progress = (
                    {"EMP9": 35, "EMP6": 80}.get(e, rnd.choice([30, 45, 60, 70, 85, 100]))
                    if n != 2
                    else rnd.choice([50, 100])
                )
                t["goals"].append(
                    dict(
                        goal_id=f"GOAL-{e[3:]}-{n + 1}",
                        employee_id=e,
                        goal_title=titles[(n + int(e[3:])) % 4],
                        weight_pct=w,
                        progress_pct=progress,
                        goal_status="Completed"
                        if progress == 100
                        else "At risk"
                        if progress < 50
                        else "On track",
                    )
                )

    t["job_changes"] = []
    promoted = {}
    ladder = [
        e
        for e, p in people.items()
        if int(e[3:]) >= 20
        and p["grade"] in ("G2", "G3")
        and p["employment_status"] == "Active"
        and p["hire_date"] < date(2024, 1, 1)
    ]
    for n, e in enumerate(
        ["EMP8", *rnd.sample([x for x in ladder if (rating.get((x, "FY2025")) or 0) >= 3.5], 5)]
    ):
        p, when = people[e], date(2026, 4, 1)
        below = f"G{int(p['grade'][1]) - 1}"
        was = DEPTS[p["department_id"]][5].get(below, "Staff")
        promoted[e] = (below, when)
        t["job_changes"].append(
            dict(
                change_id=f"CHG-{n + 1:03d}",
                employee_id=e,
                effective_date=when,
                change_type="Promotion",
                from_designation=was if e != "EMP8" else "Staff",
                to_designation=p["designation"],
                from_grade=below,
                to_grade=p["grade"],
                from_department_id=p["department_id"],
                to_department_id=p["department_id"],
            )
        )
    movers = [
        e
        for e, p in people.items()
        if p["department_id"] == "D02"
        and int(e[3:]) >= 20
        and p["hire_date"] < date(2025, 1, 1)
        and e not in promoted
    ][:2]
    for n, e in enumerate(movers):
        p = people[e]
        t["job_changes"].append(
            dict(
                change_id=f"CHG-{n + 101}",
                employee_id=e,
                effective_date=date(2025, 7 + n, 1),
                change_type="Transfer",
                from_designation="Support Specialist",
                to_designation=p["designation"],
                from_grade=p["grade"],
                to_grade=p["grade"],
                from_department_id="D03",
                to_department_id="D02",
            )
        )

    # Pay: one revision each April by rating, more on promotion.
    t["salary_structures"], pay = [], {}
    for e, p in people.items():
        lo, hi = BANDS[p["grade"]]
        now = {
            "EMP2": 9600,
            "EMP6": 540,
            "EMP4": 1850,
            "EMP5": 4200,
            "EMP7": 6400,
            "EMP3": 4300,
        }.get(e) or round(rnd.uniform(lo * 1.05, hi * 0.92) / 10) * 10
        steps = [
            d
            for d in (date(2025, 4, 1), date(2026, 4, 1))
            if d > p["hire_date"] and d <= until(e, TODAY)
        ]
        amount, rows = now * 1000, []
        for d in reversed(steps):
            r = rating.get((e, "FY2025" if d.year == 2026 else "FY2024")) or 3
            raise_ = 0.15 if promoted.get(e, (0, 0))[1] == d else 0.04 + 0.02 * max(0, r - 3) * 2
            rows.append((d, amount))
            amount = round(amount / (1 + raise_) / 1000) * 1000
        rows = [(p["hire_date"], amount), *reversed(rows)]
        for n, (d, a) in enumerate(rows):
            end = rows[n + 1][0] - timedelta(days=1) if n + 1 < len(rows) else None
            basic, hra = round(a * 0.5), round(a * 0.2)
            t["salary_structures"].append(
                dict(
                    employee_id=e,
                    effective_from=d,
                    effective_to=end,
                    annual_ctc_inr=a,
                    basic_inr=basic,
                    hra_inr=hra,
                    allowances_inr=a - basic - hra,
                    is_current=end is None,
                )
            )
        pay[e] = rows

    # Leave, then attendance that agrees with it.
    t["leave_requests"], used, away, n = [], {}, {}, 0
    for e, p in people.items():
        start, end = max(date(2026, 1, 1), p["hire_date"]), until(e, date(2026, 12, 24))
        if end < date(2026, 1, 15):
            continue
        days = working_days(start, end)
        share = len(days) / 252
        plans = [
            ("Annual", {"EMP6": 12, "EMP9": 21}.get(e, round(rnd.uniform(6, 20) * share))),
            ("Sick", {"EMP6": 4, "EMP9": 9}.get(e, round(rnd.uniform(0, 7) * share))),
            ("Casual", {"EMP6": 3}.get(e, round(rnd.uniform(0, 5) * share))),
        ]
        if e in ("EMP33", "EMP71"):
            plans.append(("Maternity" if p["full_name"].split()[0] in FEMALE else "Paternity", 10))
        for kind, total in plans:
            while total > 0:
                size = min(
                    total,
                    rnd.choice([1, 2, 3, 5]) if kind not in ("Maternity", "Paternity") else total,
                )
                at = rnd.randrange(0, max(1, len(days) - size))
                block = days[at : at + size]
                if any(d in away.setdefault(e, set()) for d in block):
                    continue
                away[e] |= set(block)
                n, total = n + 1, total - len(block)
                used[e, kind] = used.get((e, kind), 0) + len(block)
                t["leave_requests"].append(
                    dict(
                        request_id=f"LV-{n:04d}",
                        employee_id=e,
                        leave_type=kind,
                        start_date=block[0],
                        end_date=block[-1],
                        days=len(block),
                        request_status="Approved",
                    )
                )
        if rnd.random() < 0.12 and end > date(2026, 12, 1):
            n += 1
            t["leave_requests"].append(
                dict(
                    request_id=f"LV-{n:04d}",
                    employee_id=e,
                    leave_type="Annual",
                    start_date=date(2026, 12, 29),
                    end_date=date(2026, 12, 31),
                    days=3,
                    request_status=rnd.choice(["Pending", "Rejected"]),
                )
            )
    n += 1
    t["leave_requests"].append(
        dict(
            request_id=f"LV-{n:04d}",
            employee_id="EMP8",
            leave_type="Annual",
            start_date=date(2026, 12, 28),
            end_date=date(2026, 12, 31),
            days=4,
            request_status="Pending",
        )
    )
    t["leave_balances"] = []
    for e, p in people.items():
        if left.get(e, TODAY) < date(2026, 1, 1):
            continue
        share = 1 if p["hire_date"] < date(2026, 1, 1) else (13 - p["hire_date"].month) / 12
        for kind, full in (("Annual", 22), ("Sick", 10), ("Casual", 6)):
            ent = round(full * share * 2) / 2
            carry = (
                ({"EMP6": 5, "EMP9": 0}.get(e, rnd.randrange(0, 9)) if share == 1 else 0)
                if kind == "Annual"
                else 0
            )
            u = used.get((e, kind), 0)
            t["leave_balances"].append(
                dict(
                    employee_id=e,
                    leave_type=kind,
                    entitled_days=ent,
                    carried_forward_days=carry,
                    used_days=u,
                    balance_days=ent + carry - u,
                )
            )

    t["attendance_daily"], t["overtime"] = [], []
    absent_rate = {"D03": 0.022, "D04": 0.012}
    late_rate = {"D03": 0.10, "D01": 0.05}
    for e, p in people.items():
        shift = rnd.choice(["Morning", "Evening"]) if p["department_id"] == "D03" else "General"
        for d in working_days(max(date(2026, 1, 1), p["hire_date"]), until(e, date(2026, 12, 24))):
            r = rnd.random()
            late = 0
            if d in away.get(e, ()):
                status, hours = "On leave", 0
            elif r < {"EMP9": 0.05}.get(e, absent_rate.get(p["department_id"], 0.004)):
                status, hours = "Absent", 0
            else:
                status = (
                    "Remote" if p["department_id"] != "D03" and rnd.random() < 0.3 else "Present"
                )
                if status == "Present" and rnd.random() < {"EMP9": 0.22, "EMP6": 0.03}.get(
                    e, late_rate.get(p["department_id"], 0.03)
                ):
                    late = rnd.choice([5, 10, 20, 25, 40])
                hours = round(8 + rnd.choice([0, 0, 0.25, 0.5]) - late / 60, 2)
            t["attendance_daily"].append(
                dict(
                    employee_id=e,
                    work_date=d,
                    shift=shift,
                    attendance_status=status,
                    minutes_late=late,
                    hours_worked=hours,
                )
            )
            weight = {"D01": 0.05, "D03": 0.09}.get(p["department_id"], 0.01) * (
                2.2 if d.month in (10, 11) else 1
            )
            if hours and p["grade"] in ("G1", "G2") and rnd.random() < weight:
                t["overtime"].append(
                    dict(
                        overtime_id=f"OT-{len(t['overtime']) + 1:05d}",
                        employee_id=e,
                        work_date=d,
                        hours=rnd.choice([1, 1.5, 2, 3, 4]),
                        approval_status="Pending"
                        if d > date(2026, 12, 10)
                        else rnd.choices(["Approved", "Rejected"], [9, 1])[0],
                    )
                )
    ot = {}
    for o in t["overtime"]:
        if o["approval_status"] == "Approved":
            key = o["employee_id"], o["work_date"].replace(day=1)
            ot[key] = ot.get(key, 0) + o["hours"]
    t["payslips"] = []
    for e, p in people.items():
        for m in months(
            max(date(2025, 1, 1), (p["hire_date"] + timedelta(days=31)).replace(day=1)),
            until(e, date(2026, 11, 30)).replace(day=1),
        ):
            ctc = [a for d, a in pay[e] if d <= m][-1]
            basic = ctc * 0.5 / 12
            extra = round(
                ot.get((e, m), 0) * basic * 2 / 208
            )  # overtime at twice the basic hourly rate
            gross = round(ctc / 12) + extra
            pf, pt, tax, ins = min(1800, round(basic * 0.12)), 200, round(income_tax(ctc) / 12), 500
            t["payslips"].append(
                dict(
                    payslip_id=f"PS-{m:%Y%m}-{e[3:]}",
                    employee_id=e,
                    pay_month=m,
                    gross_pay_inr=gross,
                    overtime_pay_inr=extra,
                    provident_fund_inr=pf,
                    professional_tax_inr=pt,
                    income_tax_inr=tax,
                    insurance_inr=ins,
                    total_deductions_inr=pf + pt + tax + ins,
                    net_pay_inr=gross - pf - pt - tax - ins,
                )
            )
    t["statutory_filings"] = []
    for kind, col, day in (
        ("Provident Fund", "provident_fund_inr", 15),
        ("Professional Tax", "professional_tax_inr", 20),
        ("TDS", "income_tax_inr", 7),
    ):
        for m in months(date(2026, 1, 1), date(2026, 11, 1)):
            due = (m + timedelta(days=32)).replace(day=day)
            late = (kind, m.month) in {("Provident Fund", 6), ("TDS", 9)}
            pending = (kind, m.month) == ("Professional Tax", 11)
            t["statutory_filings"].append(
                dict(
                    filing_id=f"SF-{''.join(w[0] for w in kind.split())}-{m:%Y%m}",
                    filing_type=kind,
                    period_month=m,
                    due_date=due,
                    filed_on=None if pending else due + timedelta(days=4 if late else -2),
                    amount_inr=sum(s[col] for s in t["payslips"] if s["pay_month"] == m),
                    status="Pending" if pending else "Filed late" if late else "Filed on time",
                )
            )
    active = [e for e, p in people.items() if p["employment_status"] == "Active"]
    (
        t["tax_declarations"],
        t["benefit_enrollments"],
        t["training_records"],
        t["certifications"],
        t["asset_allocations"],
    ) = [], [], [], [], []
    for e in active:
        for section, cap in (("80C", 150_000), ("80D", 25_000), ("HRA", 180_000)):
            if section == "80C" or rnd.random() < 0.5 or e == "EMP6":
                dec = round(rnd.uniform(0.4, 1) * cap / 500) * 500
                proof = rnd.choices(["Verified", "Submitted", "Missing"], [6, 2, 2])[0]
                t["tax_declarations"].append(
                    dict(
                        declaration_id=f"TD-{e[3:]}-{section}",
                        employee_id=e,
                        section=section,
                        declared_inr=dec,
                        approved_inr=dec if proof == "Verified" else 0,
                        proof_status=proof,
                    )
                )
        for plan, cover in (
            ("Group medical", 500_000),
            ("Group life", 2_000_000),
            ("Wellness allowance", 12_000),
        ):
            if plan == "Group medical" and e in ("EMP45", "EMP62", "EMP90"):
                continue  # not enrolled: a gap to find
            if plan != "Wellness allowance" or rnd.random() < 0.6:
                t["benefit_enrollments"].append(
                    dict(
                        enrollment_id=f"BE-{e[3:]}-{plan.split()[-1]}",
                        employee_id=e,
                        plan=plan,
                        coverage_inr=cover,
                        dependents_covered=rnd.randrange(0, 4) if plan == "Group medical" else 0,
                        enrolled_on=people[e]["hire_date"] + timedelta(days=30),
                    )
                )
    courses = [
        ("Information Security Awareness", True, 4),
        ("Prevention of Sexual Harassment", True, 3),
        ("Code of Conduct Refresher", True, 2),
        ("Leadership Essentials", False, 12),
        ("Cloud Fundamentals", False, 16),
        ("Customer Communication", False, 8),
    ]
    for e, p in people.items():
        for n, (course, must, hours) in enumerate(courses):
            if must or rnd.random() < {"D01": 0.55, "D04": 0.15}.get(p["department_id"], 0.35):
                done = (
                    e not in ("EMP9",) and rnd.random() > {"D04": 0.3}.get(p["department_id"], 0.08)
                    if must
                    else True
                )
                if e in left and left[e] < date(2026, 6, 1):
                    continue
                on = date(2026, 1 + rnd.randrange(0, 6), 10) if done else None
                on = max(on, p["hire_date"] + timedelta(days=20)) if on else None
                t["training_records"].append(
                    dict(
                        training_id=f"TR-{e[3:]}-{n + 1}",
                        employee_id=e,
                        course=course,
                        is_mandatory=must,
                        hours=hours if on else 0,
                        completed_on=on,
                        training_status="Completed" if on else "Overdue",
                    )
                )
        if e in active and (rnd.random() < 0.3 or e == "EMP8"):
            cert = rnd.choice(
                {
                    "D01": ["Cloud Solutions Architect", "Kubernetes Administrator"],
                    "D06": ["Chartered Accountant"],
                    "D07": ["SHRM Certified Professional"],
                }.get(
                    p["department_id"],
                    ["Project Management Professional", "Certified Scrum Master"],
                )
            )
            issued = date(2024, 1, 15) + timedelta(days=rnd.randrange(0, 700))
            t["certifications"].append(
                dict(
                    certification_id=f"CERT-{e[3:]}",
                    employee_id=e,
                    certification=cert,
                    issued_on=issued,
                    expires_on=issued.replace(year=issued.year + 3, day=15),
                )
            )
        for n, kind in enumerate(
            [
                "Laptop",
                "Access card",
                *(["Monitor"] if rnd.random() < 0.5 else []),
                *(["Phone"] if p["department_id"] == "D04" else []),
            ]
        ):
            back = left[e] + timedelta(days=rnd.choice([0, 2, 4])) if e in left else None
            if (
                e in left
                and [x for x in t["exits"] if x["employee_id"] == e][0]["clearance_status"]
                == "Pending"
                and kind == "Laptop"
            ):
                back = None  # why clearance is pending
            t["asset_allocations"].append(
                dict(
                    asset_tag=f"AST-{e[3:]}-{n + 1}",
                    employee_id=e,
                    asset_type=kind,
                    issued_on=p["hire_date"],
                    returned_on=back,
                    acknowledged=not (e == "EMP10" and kind == "Laptop") and rnd.random() > 0.06,
                )
            )
    t["open_positions"] = []
    for n, (d, title, opened, days) in enumerate(
        [
            ("D01", "Senior Software Engineer", date(2026, 2, 2), 74),
            ("D01", "Software Engineer", date(2026, 5, 4), 58),
            ("D01", "Software Engineer", date(2026, 9, 7), None),
            ("D03", "Support Associate", date(2026, 3, 2), 28),
            ("D03", "Support Specialist", date(2026, 6, 1), 33),
            ("D03", "Support Associate", date(2026, 10, 5), None),
            ("D04", "Account Executive", date(2026, 4, 6), 41),
            ("D04", "Account Executive", date(2026, 11, 2), None),
            ("D07", "HR Executive", date(2026, 8, 3), None),
            ("D02", "Product Manager", date(2026, 1, 12), 66),
        ]
    ):
        t["open_positions"].append(
            dict(
                requisition_id=f"REQ-{n + 1:03d}",
                department_id=d,
                designation=title,
                opened_on=opened,
                filled_on=opened + timedelta(days=days) if days else None,
                status="Filled" if days else "On hold" if d == "D07" else "Open",
            )
        )
    pick = [e for e in active if int(e[3:]) >= 20]
    sup, sal, eng = (
        [e for e in pick if people[e]["department_id"] == d] for d in ("D03", "D04", "D01")
    )
    cases = [
        (sup[1], "Workload and shifts", "Medium", date(2026, 3, 9), date(2026, 4, 2)),
        (sup[2], "Workload and shifts", "High", date(2026, 9, 14), None),
        (sup[4], "Manager conduct", "High", date(2026, 10, 5), None),
        (sal[1], "Pay and incentives", "Medium", date(2026, 5, 11), date(2026, 6, 19)),
        (sal[3], "Harassment", "High", date(2026, 7, 6), date(2026, 8, 28)),
        (eng[2], "Workload and shifts", "Low", date(2026, 6, 1), date(2026, 6, 12)),
        ("EMP9", "Manager conduct", "Medium", date(2026, 11, 16), None),
        (sup[5], "Pay and incentives", "Low", date(2026, 2, 3), date(2026, 2, 20)),
    ]
    t["grievances"] = [
        dict(
            case_id=f"GR-2026-{n + 1:03d}",
            employee_id=e,
            case_category=c,
            severity=s,
            opened_on=o,
            closed_on=x,
            case_status="Closed" if x else "Open",
            narrative=f"Restricted investigation notes for case {n + 1}.",
        )
        for n, (e, c, s, o, x) in enumerate(cases)
    ]
    t["disciplinary_actions"] = [
        dict(
            action_id=f"DA-2026-{n + 1:03d}",
            employee_id=e,
            action_type=a,
            issued_on=d,
            reason_code=r,
        )
        for n, (e, a, d, r) in enumerate(
            [
                ("EMP9", "Verbal warning", date(2026, 10, 12), "Attendance"),
                (sal[2], "Written warning", date(2026, 6, 22), "Policy breach"),
                (sup[3], "Verbal warning", date(2026, 4, 20), "Attendance"),
                (sal[4], "Final warning", date(2026, 9, 3), "Expense claims"),
            ]
        )
    ]
    return t


if __name__ == "__main__":
    for table, rows in build().items():
        print(f"{table:24}{len(rows):7}")
