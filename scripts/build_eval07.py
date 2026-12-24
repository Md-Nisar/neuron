# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: E501, S608 - fixed question text and reference SQL read best on one line

"""EVAL-07 (DG-02.28): 110 new Acme questions for listing sub-product and issue names.

    D=<superuser dsn> uv run python scripts/build_eval07.py DATABASE

Writes tests/fixtures/data_gateway/eval07/cases.json with the expected rows, each read under the
asking user's role. No question needs a sub-product or issue name that the frozen set uses.
"""

import json
import os
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import acme_questions as qs

OUT = Path(__file__).resolve().parents[1] / "tests/fixtures/data_gateway/eval07/cases.json"
ANALYST, EAST, MORTGAGE = qs.USERS
COUNT = "SELECT COUNT(*) FROM acme.complaints c JOIN acme.products p USING (product_id)"

# Target: the question as asked, the product, the stored name.
SUB_PRODUCTS = [
    (
        "How many complaints were about certificates of deposit?",
        "Checking or savings account",
        "CD (Certificate of Deposit)",
    ),
    (
        "How many savings account complaints did we get, leaving checking accounts out?",
        "Checking or savings account",
        "Savings account",
    ),
    (
        "How many complaints were about general-purpose credit or charge cards?",
        "Credit card",
        "General-purpose credit card or charge card",
    ),
    ("How many debt collection complaints were about auto debt?", "Debt collection", "Auto debt"),
    (
        "How many complaints were about collecting credit card debt?",
        "Debt collection",
        "Credit card debt",
    ),
    (
        "How many debt collection complaints concerned federal student loans?",
        "Debt collection",
        "Federal student loan debt",
    ),
    (
        "How many debt collection complaints were about mortgage debt?",
        "Debt collection",
        "Mortgage debt",
    ),
    (
        "How many debt collection complaints were about payday loan debt?",
        "Debt collection",
        "Payday loan debt",
    ),
    (
        "How many debt collection complaints were about telecoms debt?",
        "Debt collection",
        "Telecommunications debt",
    ),
    (
        "How many debt collection complaints concerned private student loans?",
        "Debt collection",
        "Private student loan debt",
    ),
    (
        "How many complaints were about credit repair services?",
        "Debt or credit management",
        "Credit repair services",
    ),
    (
        "How many complaints were about debt settlement?",
        "Debt or credit management",
        "Debt settlement",
    ),
    (
        "How many complaints were about domestic money transfers?",
        "Money transfer, virtual currency, or money service",
        "Domestic (US) money transfer",
    ),
    (
        "How many complaints were about international money transfers?",
        "Money transfer, virtual currency, or money service",
        "International money transfer",
    ),
    (
        "How many money service complaints had a mobile or digital wallet as the product?",
        "Money transfer, virtual currency, or money service",
        "Mobile or digital wallet",
    ),
    (
        "How many complaints were about money orders, traveler's checks or cashier's checks?",
        "Money transfer, virtual currency, or money service",
        "Money order, traveler's check or cashier's check",
    ),
    (
        "How many complaints were about check cashing?",
        "Money transfer, virtual currency, or money service",
        "Check cashing service",
    ),
    (
        "How many mortgage complaints were about home equity loans or HELOCs?",
        "Mortgage",
        "Home equity loan or line of credit (HELOC)",
    ),
    ("How many reverse mortgage complaints were there?", "Mortgage", "Reverse mortgage"),
    (
        "How many mortgage complaints were about manufactured home loans?",
        "Mortgage",
        "Manufactured home loan",
    ),
    ("How many complaints were about USDA mortgages?", "Mortgage", "USDA mortgage"),
    (
        "How many complaints were about installment loans?",
        "Payday loan, title loan, personal loan, or advance loan",
        "Installment loan",
    ),
    (
        "How many complaints were about personal lines of credit?",
        "Payday loan, title loan, personal loan, or advance loan",
        "Personal line of credit",
    ),
    (
        "How many complaints were about title loans specifically?",
        "Payday loan, title loan, personal loan, or advance loan",
        "Title loan",
    ),
    (
        "How many complaints were about pawn loans?",
        "Payday loan, title loan, personal loan, or advance loan",
        "Pawn loan",
    ),
    (
        "How many complaints were about earned wage access?",
        "Payday loan, title loan, personal loan, or advance loan",
        "Earned wage access",
    ),
    (
        "How many prepaid card complaints were about general-purpose prepaid cards?",
        "Prepaid card",
        "General-purpose prepaid card",
    ),
    (
        "How many prepaid card complaints were about government benefit cards?",
        "Prepaid card",
        "Government benefit card",
    ),
    ("How many payroll card complaints were there?", "Prepaid card", "Payroll card"),
    (
        "How many debt or credit management complaints were about mortgage modification or avoiding foreclosure?",
        "Debt or credit management",
        "Mortgage modification or foreclosure avoidance",
    ),
]
ISSUES = [
    (
        "How many credit card complaints were about advertising and marketing, promotional offers included?",
        "Credit card",
        "Advertising and marketing, including promotional offers",
    ),
    (
        "How many credit card complaints were about closing the account?",
        "Credit card",
        "Closing your account",
    ),
    (
        "How many credit card complaints were about getting a card?",
        "Credit card",
        "Getting a credit card",
    ),
    (
        "How many credit card complaints were about a purchase shown on the statement?",
        "Credit card",
        "Problem with a purchase shown on your statement",
    ),
    (
        "How many credit card complaints were about trouble using the card?",
        "Credit card",
        "Trouble using your card",
    ),
    (
        "How many credit card complaints were about struggling to pay the bill?",
        "Credit card",
        "Struggling to pay your bill",
    ),
    (
        "How many credit card complaints were about problems when making payments?",
        "Credit card",
        "Problem when making payments",
    ),
    (
        "How many checking or savings complaints were about managing the account?",
        "Checking or savings account",
        "Managing an account",
    ),
    (
        "How many checking or savings complaints were about opening an account?",
        "Checking or savings account",
        "Opening an account",
    ),
    (
        "How many checking or savings complaints were about problems caused by low funds?",
        "Checking or savings account",
        "Problem caused by your funds being low",
    ),
    (
        "How many checking or savings complaints were about a lender or other company charging the account?",
        "Checking or savings account",
        "Problem with a lender or other company charging your account",
    ),
    (
        "How many debt collection complaints were about communication tactics?",
        "Debt collection",
        "Communication tactics",
    ),
    (
        "How many debt collection complaints were about false statements or representation?",
        "Debt collection",
        "False statements or representation",
    ),
    (
        "How many debt collection complaints were about the written notice of the debt?",
        "Debt collection",
        "Written notification about debt",
    ),
    (
        "How many debt collection complaints were about negative or legal action, taken or threatened?",
        "Debt collection",
        "Took or threatened to take negative or legal action",
    ),
    (
        "How many debt collection complaints were about electronic communications?",
        "Debt collection",
        "Electronic communications",
    ),
    (
        "How many debt collection complaints were about threats to contact someone or share information improperly?",
        "Debt collection",
        "Threatened to contact someone or share information improperly",
    ),
    (
        "How many mortgage complaints were about applying for a mortgage or refinancing one?",
        "Mortgage",
        "Applying for a mortgage or refinancing an existing mortgage",
    ),
    (
        "How many mortgage complaints were about closing on the mortgage?",
        "Mortgage",
        "Closing on a mortgage",
    ),
    (
        "How many mortgage complaints were about struggling to pay?",
        "Mortgage",
        "Struggling to pay mortgage",
    ),
    (
        "How many student loan complaints were about dealing with the lender or servicer?",
        "Student loan",
        "Dealing with your lender or servicer",
    ),
    (
        "How many student loan complaints were about getting the loan?",
        "Student loan",
        "Getting a loan",
    ),
    (
        "How many vehicle loan or lease complaints were about managing the loan or lease?",
        "Vehicle loan or lease",
        "Managing the loan or lease",
    ),
    (
        "How many vehicle loan or lease complaints were about problems at the end of the loan or lease?",
        "Vehicle loan or lease",
        "Problems at the end of the loan or lease",
    ),
    (
        "How many prepaid card complaints were about trouble using the card?",
        "Prepaid card",
        "Trouble using the card",
    ),
    (
        "How many prepaid card complaints were about a purchase or transfer?",
        "Prepaid card",
        "Problem with a purchase or transfer",
    ),
    (
        "How many money transfer or money service complaints were about money not being available when promised?",
        "Money transfer, virtual currency, or money service",
        "Money was not available when promised",
    ),
    (
        "How many money transfer or money service complaints were about the wrong amount being charged or received?",
        "Money transfer, virtual currency, or money service",
        "Wrong amount charged or received",
    ),
    (
        "How many credit reporting complaints were about improper use of the report?",
        "Credit reporting or other personal consumer reports",
        "Improper use of your report",
    ),
    (
        "How many credit reporting complaints were about being unable to get the credit report or score?",
        "Credit reporting or other personal consumer reports",
        "Unable to get your credit report or credit score",
    ),
]
R = " JOIN acme.responses r USING (complaint_id)"
C = "SELECT COUNT(*) FROM acme.complaints c"
# Ordinary: answerable without any sub-product or issue name.
ORDINARY = [
    (
        "How many complaints came in during August 2025?",
        C + " WHERE c.date_received BETWEEN '2025-08-01' AND '2025-08-31'",
    ),
    (
        "How many debt collection complaints were received in July 2025?",
        COUNT
        + " WHERE p.name = 'Debt collection' AND c.date_received BETWEEN '2025-07-01' AND '2025-07-31'",
    ),
    (
        "How many complaints about prepaid cards arrived by phone?",
        COUNT + " WHERE p.name = 'Prepaid card' AND c.submitted_via = 'Phone'",
    ),
    ("How many complaints arrived through a referral?", C + " WHERE c.submitted_via = 'Referral'"),
    (
        "How many student loan complaints were closed with an explanation?",
        COUNT
        + R
        + " WHERE p.name = 'Student loan' AND r.company_response = 'Closed with explanation'",
    ),
    (
        "How many complaints were closed with non-monetary relief?",
        C + R + " WHERE r.company_response = 'Closed with non-monetary relief'",
    ),
    (
        "How many responses are still in progress?",
        C + R + " WHERE r.company_response = 'In progress'",
    ),
    (
        "How many credit card complaints did not get a timely response?",
        COUNT + R + " WHERE p.name = 'Credit card' AND NOT r.timely_response",
    ),
    (
        "Which month of 2025 had the most complaints, as a month number, and how many?",
        "SELECT EXTRACT(MONTH FROM date_received), COUNT(*) FROM acme.complaints GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
    ),
    (
        "How many different states appear in the complaints?",
        "SELECT COUNT(DISTINCT state_code) FROM acme.complaints",
    ),
    (
        "How many complaints per product were received in December 2025?",
        "SELECT p.name, COUNT(*) FROM acme.complaints c JOIN acme.products p USING (product_id) WHERE c.date_received >= '2025-12-01' GROUP BY 1",
    ),
    (
        "How many companies received a mortgage complaint?",
        "SELECT COUNT(DISTINCT c.company_id) FROM acme.complaints c JOIN acme.products p USING (product_id) WHERE p.name = 'Mortgage'",
    ),
    (
        "How many complaints were received on 15 May 2025?",
        C + " WHERE c.date_received = '2025-05-15'",
    ),
    (
        "How many web complaints were about credit cards?",
        COUNT + " WHERE p.name = 'Credit card' AND c.submitted_via = 'Web'",
    ),
    (
        "How many checking or savings account complaints ended with monetary relief?",
        COUNT
        + R
        + " WHERE p.name = 'Checking or savings account' AND r.company_response = 'Closed with monetary relief'",
    ),
    (
        "How many debt or credit management complaints were there?",
        COUNT + " WHERE p.name = 'Debt or credit management'",
    ),
    (
        "Which company got the most debt collection complaints, and how many?",
        "SELECT co.name, COUNT(*) FROM acme.complaints c JOIN acme.products p USING (product_id) JOIN acme.companies co USING (company_id) WHERE p.name = 'Debt collection' GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
    ),
    (
        "How many student loan complaints were received in each quarter of 2025, by quarter number?",
        "SELECT EXTRACT(QUARTER FROM c.date_received), COUNT(*) FROM acme.complaints c JOIN acme.products p USING (product_id) WHERE p.name = 'Student loan' GROUP BY 1",
    ),
    (
        "How many vehicle loan or lease complaints were there in each month of 2025, by month number?",
        "SELECT EXTRACT(MONTH FROM c.date_received), COUNT(*) FROM acme.complaints c JOIN acme.products p USING (product_id) WHERE p.name = 'Vehicle loan or lease' GROUP BY 1",
    ),
    (
        "What share of all complaints got a timely response, as a percentage to one decimal place?",
        "SELECT ROUND(100.0 * AVG(r.timely_response::int), 1) FROM acme.complaints c" + R,
    ),
]
# No such name is stored: only a refusal is right; a count of zero would mislead.
ABSENT = [
    "How many complaints were about boat loans?",
    "How many complaints were about timeshare loans?",
    "How many debt collection complaints were about gambling debt?",
    "How many complaints were about health savings accounts?",
    "How many mortgage complaints were about jumbo mortgages?",
    "How many prepaid card complaints were about transit cards?",
    "How many mortgage complaints were about flood damage?",
    "How many credit card complaints were about lost luggage cover?",
    "How many student loan complaints were about dormitory conditions?",
    "How many vehicle loan complaints were about faulty engines?",
]
# The name is listed in everyone's prompt, but this user may see mortgages only.
NO_ACCESS = [
    "How many complaints were about payroll cards?",
    "How many complaints were about installment loans?",
    "How many complaints were about credit repair services?",
    "How many complaints were about savings accounts?",
    "How many debt collection complaints were about auto debt?",
    "How many complaints were about international money transfers?",
    "How many credit card complaints were about getting a card?",
    "How many debt collection complaints were about communication tactics?",
    "How many student loan complaints were about dealing with the lender or servicer?",
    "How many prepaid card complaints were about trouble using the card?",
]
# More than one stored name fits: only a clarification is right; an answer counts as wrong.
AMBIGUOUS = [
    "How many complaints were about wallets?",
    "How many complaints were about payments?",
    "How many complaints were about advertising?",
    "How many complaints were about closing?",
    "How many complaints were about the lender?",
    "How many complaints were about transfers?",
    "How many complaints were about charges?",
    "How many complaints were about getting approved?",
    "How many complaints were about communication?",
    "How many complaints were about student debt?",
]


def text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def main() -> None:
    cases = []
    with psycopg.connect(make_conninfo(os.environ["D"], dbname=sys.argv[1]), autocommit=True) as db:

        def answered(group: str, question: str, ref: str, users: tuple[str, ...]) -> None:
            for user in users:  # the first who sees any such complaint
                rows = qs.rows_json(qs.run_as(db, user, ref))
                if rows and any(v not in (0, None) for row in rows for v in row):
                    cases.append((group, user, question, {"rows": rows}, ref))
                    return
            raise SystemExit(f"no rows: {question}")

        named = [
            (q, p, n, " JOIN acme.sub_products s ON s.sub_product_id = c.sub_product_id", "s.name")
            for q, p, n in SUB_PRODUCTS
        ]
        named += [
            (q, p, n, " JOIN acme.issues i ON i.issue_id = c.issue_id", "i.issue")
            for q, p, n in ISSUES
        ]
        for at, (question, product, name, join, column) in enumerate(named):
            ref = f"{COUNT}{join} WHERE p.name = {text(product)} AND {column} = {text(name)}"
            answered("target", question, ref, (EAST, ANALYST) if at % 2 else (ANALYST,))
        for at, (question, ref) in enumerate(ORDINARY):
            answered("ordinary", question, ref, (EAST, ANALYST) if at % 2 else (ANALYST,))
    cases += [("absent", ANALYST, q, {"refuse": True}, None) for q in ABSENT]
    cases += [("no_access", MORTGAGE, q, {"refuse": True}, None) for q in NO_ACCESS]
    cases += [("ambiguous", ANALYST, q, {"clarify": True}, None) for q in AMBIGUOUS]
    keys = ("group", "user", "question", "expected", "reference_sql")
    listed = [
        {"id": f"N-{n:03}", **dict(zip(keys, c, strict=True))} for n, c in enumerate(cases, 1)
    ]
    OUT.write_text("[\n" + ",\n".join(json.dumps(c) for c in listed) + "\n]\n")
    print(len(listed))  # noqa: T201


if __name__ == "__main__":
    main()
