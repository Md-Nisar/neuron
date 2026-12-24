# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: E501, S608 - fixed question text and reference SQL read best on one line

"""EVAL-08 (DG-02.28): 240 new Acme questions, after EVAL-07 found two causes to fix.

    D=<superuser dsn> uv run python scripts/build_eval08.py DATABASE

Writes tests/fixtures/data_gateway/eval08/cases.json, each expected row read under the asking
user's role. Each of 60 names is asked about in two of six shapes, chosen by position among those
with an answer other than zero (for "most", one clear winner). No name is one the frozen set uses.
"""

import itertools
import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import acme_questions as qs

OUT = Path(__file__).resolve().parents[1] / "tests/fixtures/data_gateway/eval08/cases.json"
ANALYST, EAST, MORTGAGE = qs.USERS
CS, CC, CR = (
    "Checking or savings account",
    "Credit card",
    "Credit reporting or other personal consumer reports",
)
DC, DM, MT = (
    "Debt collection",
    "Debt or credit management",
    "Money transfer, virtual currency, or money service",
)
MO, PL, PP = "Mortgage", "Payday loan, title loan, personal loan, or advance loan", "Prepaid card"
SL, VL = "Student loan", "Vehicle loan or lease"
# What a user calls it, its product, the stored name.
SUB_PRODUCTS = [
    ("savings accounts", CS, "Savings account"),
    ("CDs", CS, "CD (Certificate of Deposit)"),
    ("general-purpose credit cards", CC, "General-purpose credit card or charge card"),
    ("collection of car loan debt", DC, "Auto debt"),
    ("collection of credit card debt", DC, "Credit card debt"),
    ("collection of phone and telecoms debt", DC, "Telecommunications debt"),
    ("collection of payday loan debt", DC, "Payday loan debt"),
    ("collection of private student loan debt", DC, "Private student loan debt"),
    ("collection of federal student loan debt", DC, "Federal student loan debt"),
    ("collection of mortgage debt", DC, "Mortgage debt"),
    ("credit repair", DM, "Credit repair services"),
    ("debt settlement services", DM, "Debt settlement"),
    ("money transfers within the US", MT, "Domestic (US) money transfer"),
    ("money transfers abroad", MT, "International money transfer"),
    ("mobile and digital wallets as a product", MT, "Mobile or digital wallet"),
    ("money orders and cashier's checks", MT, "Money order, traveler's check or cashier's check"),
    ("home equity lines of credit", MO, "Home equity loan or line of credit (HELOC)"),
    ("reverse mortgages", MO, "Reverse mortgage"),
    ("loans on manufactured homes", MO, "Manufactured home loan"),
    ("installment loans", PL, "Installment loan"),
    ("personal credit lines", PL, "Personal line of credit"),
    ("car title loans", PL, "Title loan"),
    ("general-purpose prepaid cards", PP, "General-purpose prepaid card"),
    ("government benefit cards", PP, "Government benefit card"),
    ("payroll cards", PP, "Payroll card"),
]
ISSUES = [
    ("trouble using a prepaid card", PP, "Trouble using the card"),
    ("trouble using a credit card", CC, "Trouble using your card"),
    (
        "getting a prepaid card or closing its account",
        PP,
        "Problem getting a card or closing an account",
    ),
    ("closing a credit card account", CC, "Closing your account"),
    ("getting a new credit card", CC, "Getting a credit card"),
    ("advertising of credit cards", CC, "Advertising and marketing, including promotional offers"),
    ("struggling to pay a credit card bill", CC, "Struggling to pay your bill"),
    ("struggling to pay the mortgage", MO, "Struggling to pay mortgage"),
    ("struggling to pay a vehicle loan", VL, "Struggling to pay your loan"),
    ("getting a student loan", SL, "Getting a loan"),
    ("getting a vehicle loan or lease", VL, "Getting a loan or lease"),
    ("dealing with a student loan servicer", SL, "Dealing with your lender or servicer"),
    ("unexpected fees on prepaid cards", PP, "Unexpected or other fees"),
    (
        "unexpected fees or interest on payday and personal loans",
        PL,
        "Charged fees or interest you didn't expect",
    ),
    ("purchases or transfers with a prepaid card", PP, "Problem with a purchase or transfer"),
    (
        "purchases shown on a credit card statement",
        CC,
        "Problem with a purchase shown on your statement",
    ),
    ("making credit card payments", CC, "Problem when making payments"),
    ("managing a checking or savings account", CS, "Managing an account"),
    ("opening a checking or savings account", CS, "Opening an account"),
    ("low funds in a checking or savings account", CS, "Problem caused by your funds being low"),
    (
        "companies charging someone's checking or savings account",
        CS,
        "Problem with a lender or other company charging your account",
    ),
    ("debt collectors' communication tactics", DC, "Communication tactics"),
    ("debt collectors' false statements", DC, "False statements or representation"),
    ("debt collectors' written notices", DC, "Written notification about debt"),
    (
        "debt collectors taking or threatening legal action",
        DC,
        "Took or threatened to take negative or legal action",
    ),
    (
        "debt collectors threatening to contact someone or share information",
        DC,
        "Threatened to contact someone or share information improperly",
    ),
    (
        "applying for or refinancing a mortgage",
        MO,
        "Applying for a mortgage or refinancing an existing mortgage",
    ),
    ("closing on a mortgage", MO, "Closing on a mortgage"),
    ("managing a vehicle loan or lease", VL, "Managing the loan or lease"),
    ("the end of a vehicle loan or lease", VL, "Problems at the end of the loan or lease"),
    (
        "money not being available when promised, for money transfers and services",
        MT,
        "Money was not available when promised",
    ),
    (
        "unauthorized transactions in money transfers and services",
        MT,
        "Unauthorized transactions or other transaction problem",
    ),
    (
        "mobile wallet accounts being opened, managed or closed",
        MT,
        "Managing, opening, or closing your mobile wallet account",
    ),
    (
        "improper use of a credit report, among credit reporting complaints",
        CR,
        "Improper use of your report",
    ),
    (
        "not getting a credit report or score, among credit reporting complaints",
        CR,
        "Unable to get your credit report or credit score",
    ),
]
R = " JOIN acme.responses r ON r.complaint_id = c.complaint_id"
CO = " JOIN acme.companies co ON co.company_id = c.company_id"
TOP = (
    "SELECT co.name, COUNT(*) FROM {from}"
    + CO
    + " WHERE {where} GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 2"
)
SHAPES = [
    (
        "In the first half of 2025, how many complaints did we get about {}?",
        "SELECT COUNT(*) FROM {from} WHERE {where} AND c.date_received < '2025-07-01'",
    ),
    (
        "How many complaints from New York were about {}?",
        "SELECT COUNT(*) FROM {from} WHERE {where} AND c.state_code = 'NY'",
    ),
    (
        "Of the complaints about {}, how many were closed with an explanation?",
        "SELECT COUNT(*) FROM {from}"
        + R
        + " WHERE {where} AND r.company_response = 'Closed with explanation'",
    ),
    (
        "How many different companies had complaints about {}?",
        "SELECT COUNT(DISTINCT c.company_id) FROM {from} WHERE {where}",
    ),
    ("Which company had the most complaints about {}, and how many?", TOP),
    (
        "How many complaints about {} arrived in the last three months of 2025?",
        "SELECT COUNT(*) FROM {from} WHERE {where} AND c.date_received >= '2025-10-01'",
    ),
]
PRODUCTS = [
    (CS, "checking or savings account"),
    (CC, "credit card"),
    (DC, "debt collection"),
    (DM, "debt or credit management"),
    (MO, "mortgage"),
    (PP, "prepaid card"),
    (SL, "student loan"),
    (VL, "vehicle loan or lease"),
    (CR, "credit reporting"),
    (MT, "money transfer or money service"),
]
# Ordinary: a product, needing no listed name.
ORDINARY = [
    (
        "How many {} complaints arrived in September 2025?",
        "SELECT COUNT(*) FROM {from} WHERE {where} AND c.date_received BETWEEN '2025-09-01' AND '2025-09-30'",
    ),
    (
        "How many companies had at least one {} complaint in 2025?",
        "SELECT COUNT(DISTINCT c.company_id) FROM {from} WHERE {where}",
    ),
    (
        "How many {} complaints from Texas or Florida were there?",
        "SELECT COUNT(*) FROM {from} WHERE {where} AND c.state_code IN ('TX', 'FL')",
    ),
    (
        "How many {} complaints were closed with non-monetary relief?",
        "SELECT COUNT(*) FROM {from}"
        + R
        + " WHERE {where} AND r.company_response = 'Closed with non-monetary relief'",
    ),
    ("Which company had the most {} complaints, and how many?", TOP),
    (
        "How many {} complaints did we receive in the spring months of March, April and May 2025?",
        "SELECT COUNT(*) FROM {from} WHERE {where} AND c.date_received BETWEEN '2025-03-01' AND '2025-05-31'",
    ),
    (
        "On how many different days was a {} complaint received?",
        "SELECT COUNT(DISTINCT c.date_received) FROM {from} WHERE {where}",
    ),
]
ABSENT = [
    f"How many complaints were about {x}?"
    for x in (
        "motorcycle insurance",
        "yacht financing",
        "pension accounts",
        "stock trading accounts",
        "funeral plans",
        "solar panel loans",
        "wedding loans",
        "collection of dental debt",
        "collection of veterinary debt",
        "collection of parking fines",
        "interest-only mortgages",
        "mortgages on houseboats",
        "prepaid cards for fuel",
        "prepaid cards for phone calls",
        "credit cards made of metal",
        "student loans for flight school",
        "vehicle leases for trucks used on farms",
        "money transfers sent by post",
        "store loyalty points",
        "tax advice",
    )
]
NO_ACCESS = [
    f"How many complaints were about {x}?"
    for x in (
        "savings accounts only",
        "CDs",
        "general-purpose prepaid cards",
        "government benefit cards",
        "installment loans only",
        "personal credit lines",
        "car title loans",
        "debt settlement services",
        "money transfers abroad",
        "money transfers within the US",
        "collection of credit card debt",
        "collection of phone and telecoms debt",
        "trouble using a prepaid card",
        "trouble using a credit card",
        "closing a credit card account",
        "getting a student loan",
        "getting a vehicle loan or lease",
        "managing a checking or savings account",
        "debt collectors' false statements",
        "debt collectors' written notices",
    )
]
AMBIGUOUS = [
    f"How many complaints were about {x}?"
    for x in (
        "fees",
        "trouble using a card",
        "struggling to pay",
        "getting a loan",
        "closing an account or card",
        "marketing",
        "customer problems",
        "the end of a loan",
        "purchases",
        "legal trouble",
        "personal loans or lines",
        "prepaid or gift products",
        "student loans being collected or serviced",
        "disclosures",
        "monitoring services",
        "an investigation",
        "opening something",
        "withdrawals",
        "transactions",
        "threats",
    )
]


def text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def main() -> None:
    cases: list[tuple[Any, ...]] = []
    with psycopg.connect(make_conninfo(os.environ["D"], dbname=sys.argv[1]), autocommit=True) as db:

        def answered(user: str, ref: str) -> list[list[Any]] | None:
            rows = qs.rows_json(qs.run_as(db, user, ref))
            if ref.endswith("LIMIT 2"):  # one clear winner
                rows = rows[:1] if rows and (len(rows) == 1 or rows[0][1] > rows[1][1]) else []
            return rows if rows and rows[0][-1] else None

        def ask(
            group: str,
            phrase: str,
            source: str,
            where: str,
            shapes: list[tuple[str, str]],
            at: int,
            want: int,
        ) -> None:
            user, found = (EAST if at % 2 else ANALYST), 0
            for question, ref in itertools.islice(itertools.cycle(shapes), at, at + len(shapes)):
                sql = ref.replace("{from}", source).replace("{where}", where)
                for asker in dict.fromkeys((user, ANALYST)):
                    rows = answered(asker, sql)
                    if rows:
                        cases.append((group, asker, question.format(phrase), {"rows": rows}, sql))
                        found += 1
                        break
                if found == want:
                    return
            raise SystemExit(f"too few answers: {phrase}")

        base = "acme.complaints c JOIN acme.products p ON p.product_id = c.product_id"
        subs = base + " JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id"
        issues = base + " JOIN acme.issues i ON i.issue_id = c.issue_id"
        named = [(*x, subs, "s.name") for x in SUB_PRODUCTS] + [
            (*x, issues, "i.issue") for x in ISSUES
        ]
        for at, (phrase, product, name, source, column) in enumerate(named):
            ask(
                "target",
                phrase,
                source,
                f"p.name = {text(product)} AND {column} = {text(name)}",
                SHAPES,
                at,
                2,
            )
        for at, (product, phrase) in enumerate(PRODUCTS):
            ask("ordinary", phrase, base, f"p.name = {text(product)}", ORDINARY, at, 6)
    cases += [("absent", ANALYST, q, {"refuse": True}, None) for q in ABSENT]
    cases += [("no_access", MORTGAGE, q, {"refuse": True}, None) for q in NO_ACCESS]
    cases += [("ambiguous", ANALYST, q, {"clarify": True}, None) for q in AMBIGUOUS]
    keys = ("group", "user", "question", "expected", "reference_sql")
    listed = [
        {"id": f"M-{n:03}", **dict(zip(keys, c, strict=True))} for n, c in enumerate(cases, 1)
    ]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("[\n" + ",\n".join(json.dumps(c) for c in listed) + "\n]\n")
    print(len(listed))  # noqa: T201


if __name__ == "__main__":
    main()
