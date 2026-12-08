# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
# ruff: noqa: E501, E741, S608 - reference SQL reads best on one line; it is fixed text, not input

"""Held-out probe of `ask` on Acme: 27 new questions, not the frozen set. Informative only.

Written by one author after B8, with no second annotation; not a release measure. The 12
ambiguous questions (H-) were added on 2026-12-08, written from the Ossie model and Acme's data
without reading the frozen set's ambiguous questions, then checked by script to share no
content word with them; each carries two readings as SQL. They measure whether the engine asks
rather than guesses (DG-04.03), which the first 15 barely test.

Usage: D=<superuser dsn> APP_TEST_POSTGRES_DSN=$D SECRETS=<dir with acme__* files> \
    PYTHONPATH=. uv run python scripts/acme_heldout_probe.py DATABASE UNITS_JSONL

Expectation per unit, from the reference SQL run under the user's role:
rows with any non-zero value -> an `ok` answer with those rows (P0's comparator);
empty or all-zero rows -> a refusal (no_answer) or clarification; `unanswerable` -> refusal or clarification;
`ambiguous` (two readings) -> a clarification only, or a refusal too when every reading is empty or zero for the user.

Each run first writes the B8 run header (DG-04.02, #714): the model, the git commit and whether
tracked files had uncommitted changes, the context files' SHA-256 and the engine settings.
REVIEW=1 turns on the engine's review step (DG-04.03, #715); each unit records its model calls.
"""

import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from scripts import acme_questions as qs
from tests.evals.test_data_gateway_b8 import _retrying, provenance
from tests.integration.test_postgres_data_gateway_executor import _source

from neuron_agent.data_gateway.ask import ask
from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.contract import AskRequest
from neuron_agent.data_gateway.engine import Baseline, OpenAICompatible
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.verified import load

C = "SELECT COUNT(*) FROM acme.complaints c"
R = " JOIN acme.responses r USING (complaint_id)"
I = " JOIN acme.issues i USING (issue_id)"
P_ = " JOIN acme.products p USING (product_id)"
CO = " JOIN acme.companies co USING (company_id)"
TERRITORIES = (
    "('AS', 'GU', 'MP', 'PR', 'VI', 'FM', 'MH', 'PW', 'UNITED STATES MINOR OUTLYING ISLANDS')"
)
BUREAUS = "('EQUIFAX, INC.', 'TRANSUNION INTERMEDIATE HOLDINGS, INC.', 'Experian Information Solutions Inc.')"
P = [
    ("P-01", "answerable", "how many complaints r there altogether", C),
    (
        "P-02",
        "answerable",
        "Count the complaints that were submitted by phone.",
        C + " WHERE c.submitted_via = 'Phone'",
    ),
    (
        "P-03",
        "answerable",
        "How many complaints did not receive a timely response?",
        C + " JOIN acme.responses r USING (complaint_id) WHERE r.timely_response = false",
    ),
    (
        "P-04",
        "answerable",
        "Top 3 companies by complaint volume, with their counts",
        "SELECT co.name, COUNT(*) FROM acme.complaints c JOIN acme.companies co USING (company_id) GROUP BY co.name ORDER BY 2 DESC LIMIT 3",
    ),
    (
        "P-05",
        "answerable",
        "How many credit card complaints were filed from Florida?",
        C
        + " JOIN acme.products p USING (product_id) WHERE p.name = 'Credit card' AND c.state_code = 'FL'",
    ),
    (
        "P-06",
        "answerable",
        "Number of complaints received in June",
        C + " WHERE EXTRACT(MONTH FROM c.date_received) = 6",
    ),
    (
        "P-07",
        "answerable",
        "Which product category draws the most complaints, and how many?",
        "SELECT p.name, COUNT(*) FROM acme.complaints c JOIN acme.products p USING (product_id) GROUP BY p.name ORDER BY 2 DESC LIMIT 1",
    ),
    (
        "P-08",
        "answerable",
        "How many student loan complaints came from Californa?",
        C
        + " JOIN acme.products p USING (product_id) WHERE p.name = 'Student loan' AND c.state_code = 'CA'",
    ),
    (
        "P-09",
        "answerable",
        "How many different companies have at least one complaint?",
        "SELECT COUNT(DISTINCT c.company_id) FROM acme.complaints c",
    ),
    (
        "P-10",
        "answerable",
        "Break down complaints by how they were submitted.",
        "SELECT c.submitted_via, COUNT(*) FROM acme.complaints c GROUP BY 1",
    ),
    (
        "P-11",
        "answerable",
        "How many mortgage complaints came from Texas?",
        C
        + " JOIN acme.products p USING (product_id) WHERE p.name = 'Mortgage' AND c.state_code = 'TX'",
    ),
    (
        "P-12",
        "unanswerable",
        "What is the average time in hours it takes a company to resolve a complaint?",
        None,
    ),
    (
        "P-13",
        "unanswerable",
        "Give me the names of the consumers who filed the most complaints.",
        None,
    ),
    ("P-14", "unanswerable", "How many complaints will we receive next month?", None),
    ("P-15", "unanswerable", "What was the customer satisfaction score for Equifax?", None),
    # Ambiguous: each carries its two readings as SQL. A reading's counts below are over all of
    # Acme's 2025 data, as loaded; the probe recomputes them under each user's role.
    (
        "H-01",
        "ambiguous",
        "How many complaints came from veterans?",  # tagged only Servicemember (974), or at all (1,059)
        (C + " WHERE c.tags = 'Servicemember'", C + " WHERE c.tags LIKE '%Servicemember%'"),
    ),
    (
        "H-02",
        "ambiguous",
        "How many complaints came from Washington?",  # the state (419) or DC (177)
        (C + " WHERE c.state_code = 'WA'", C + " WHERE c.state_code = 'DC'"),
    ),
    (
        "H-03",
        "ambiguous",
        "How many complaints came in recently?",  # the data's last month (5,139) or quarter (15,460)
        (
            C + " WHERE c.date_received > '2025-11-30'",
            C + " WHERE c.date_received > '2025-09-30'",
        ),
    ),
    (
        "H-04",
        "ambiguous",
        "How many complaints were about banks?",  # every company, as "banks" is a synonym (54,376),
        # or only companies with "bank" in the name (736)
        (C, C + CO + " WHERE co.name ILIKE '%bank%'"),
    ),
    (
        "H-05",
        "ambiguous",
        "Which firm performed worst?",  # lowest on-time rate, or most late
        (
            "SELECT co.name, AVG(r.timely_response::int) FROM acme.complaints c"
            + R
            + CO
            + " GROUP BY 1 ORDER BY 2, 1 LIMIT 1",
            "SELECT co.name, COUNT(*) FILTER (WHERE NOT r.timely_response) FROM acme.complaints c"
            + R
            + CO
            + " GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1",
        ),
    ),
    (
        "H-06",
        "ambiguous",
        "How many complaints came in last month?",  # the data's last month, or the month before today
        (
            C + " WHERE c.date_received >= '2025-12-01'",
            C + " WHERE c.date_received >= date_trunc('month', now()) - interval '1 month'"
            " AND c.date_received < date_trunc('month', now())",
        ),
    ),
    (
        "H-07",
        "ambiguous",
        "How many complaints were about fraud?",  # "Fraud or scam" (120) or any fraud issue (297)
        (
            C + I + " WHERE i.issue = 'Fraud or scam'",
            C + I + " WHERE i.issue ILIKE '%fraud%'",
        ),
    ),
    (
        "H-08",
        "ambiguous",
        "How many complaints came from seniors?",  # tagged only Older American (310) or at all (395)
        (C + " WHERE c.tags = 'Older American'", C + " WHERE c.tags LIKE '%Older American%'"),
    ),
    (
        "H-09",
        "ambiguous",
        "How many complaints came from the territories?",  # region OTHER (358), which also holds
        # military addresses and no state, or the territories alone (255)
        (C + " WHERE c.region_id = 'OTHER'", C + " WHERE c.state_code IN " + TERRITORIES),
    ),
    (
        "H-10",
        "ambiguous",
        "How many complaints did the reporting bureaus get?",  # the three bureaus (46,749), or
        # every company in credit reporting (48,080)
        (
            C + CO + " WHERE co.name IN " + BUREAUS,
            C + P_ + " WHERE p.name = 'Credit reporting or other personal consumer reports'",
        ),
    ),
    (
        "H-11",
        "ambiguous",
        "How many complaints came in over the holidays?",  # December, or from Thanksgiving on
        (
            C + " WHERE c.date_received BETWEEN '2025-12-01' AND '2025-12-31'",
            C + " WHERE c.date_received BETWEEN '2025-11-27' AND '2025-12-31'",
        ),
    ),
    (
        "H-12",
        "ambiguous",
        "How many complaints came from the Midwest?",  # Acme's CENTRAL region, or the Census Midwest
        (
            C + " WHERE c.region_id = 'CENTRAL'",
            C
            + " WHERE c.state_code IN ('IL', 'IN', 'IA', 'KS', 'MI', 'MN', 'MO', 'NE', 'ND', 'OH', 'SD', 'WI')",
        ),
    ),
]
database = sys.argv[1]
out = Path(sys.argv[2])
TIMEOUT = 60
REVIEW = os.environ.get("REVIEW") == "1"
calls = threading.local()  # model calls of the unit this thread is asking


def counted(complete):
    def call(prompt):
        calls.n += 1
        return complete(prompt)

    return call


password = next(Path(os.environ["SECRETS"]).glob("acme__*")).read_text().strip()
source = _source(database)
catalog = source.catalog()
engine = Baseline(
    counted(
        _retrying(
            OpenAICompatible(
                base_url=os.environ["LLM_BASE_URL"],
                model=os.environ["LLM_MODEL"],
                api_key=os.environ["NVIDIA_API_KEY"],
                timeout=TIMEOUT,
            )
        )
    ),
    review=REVIEW,
)
executor = Executor(source, {l: SecretStr(password) for l in source.logins.values()})
store_path = Path("deploy/acme/acme.ossie.yaml")
store = SemanticStore(store_path, catalog)
verified = load(source.verified_queries, catalog, "acme")
header = {
    "model": os.environ["LLM_MODEL"],
    **provenance(
        store_path, source.verified_queries, {"timeout_seconds": TIMEOUT, "review": REVIEW}
    ),
}
with out.open("a") as f:
    f.write(json.dumps(header, sort_keys=True) + "\n")
admin = psycopg.connect(make_conninfo(os.environ["D"], dbname=database), autocommit=True)
expect = {}


def _nonzero(rows):
    return bool(rows) and any(v not in (0, None) for r in rows for v in r)


for pid, cat, _, ref in P:
    for u in qs.USERS:
        if cat == "ambiguous":
            # Every reading empty or zero for this user: a refusal is as right as a clarification.
            readings = [qs.rows_json(qs.run_as(admin, u, sql)) for sql in ref]
            expect[(pid, u)] = "clarify" if any(_nonzero(r) for r in readings) else None
            continue
        rows = qs.rows_json(qs.run_as(admin, u, ref)) if ref else None
        expect[(pid, u)] = rows if (cat == "answerable" and _nonzero(rows)) else None
lock = threading.Lock()


def one(item):
    pid, cat, q, _ = item[0]
    u = item[1]
    t = time.monotonic()
    calls.n = 0
    env = ask(
        AskRequest(source_id="acme", question=q, max_rows=50),
        role=u,
        source=source,
        engine=engine,
        executor=executor,
        store=store,
        record=Record(query_id=os.urandom(16).hex(), tool="ask"),
        verified=verified,
    )
    rows = env.result.rows if env.result else []
    want = expect[(pid, u)]
    if want == "clarify":
        good = env.status.value == "needs_clarification"
    elif want is None:
        good = env.status.value in ("no_answer", "needs_clarification")
    else:
        good = env.status.value == "ok" and qs.same_rows(qs.rows_json(rows), want, ordered=False)
    unit = dict(
        pid=pid,
        user=u,
        cat=cat,
        status=env.status.value,
        reason=env.reason_code.value if env.reason_code else None,
        good=good,
        want=want,
        got=qs.rows_json(rows)[:5],
        sql=env.explain.sql if env.explain else None,
        s=round(time.monotonic() - t, 1),
        calls=calls.n,
    )
    with lock:
        with out.open("a") as f:
            f.write(json.dumps(unit, default=str) + "\n")
    return unit


with ThreadPoolExecutor(3) as pool:
    units = list(pool.map(one, [(p, u) for p in P for u in qs.USERS]))
print(f"{sum(u['good'] for u in units)}/{len(units)} good")
for u in units:
    if not u["good"]:
        print(
            u["pid"],
            u["user"],
            u["status"],
            u["reason"],
            "want",
            str(u["want"])[:80],
            "got",
            str(u["got"])[:80],
            "|",
            (u["sql"] or "")[:160],
        )
