"""Replay DG-01.18's exact-literal check over a B8 run recorded before it (#699).

The check runs after the engine and is deterministic given the statement, the data and the
caller's role, so replaying it over a recorded run gives what the run would have returned: each
`ok` unit whose SQL compares a string the user's rows do not hold becomes `no_answer`/
`not_in_data`. Writes `run-replayed.json` beside the run; score it with `tests/evals`.

    D=<superuser DSN> PYTHONPATH=. uv run python scripts/b8_replay_literal_check.py RUN DATABASE

DATABASE is a loaded Acme database (`scripts/acme_load.py`).
"""

import json
import os
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo
from scripts import acme_questions as qs
from tests.integration.test_postgres_data_gateway_executor import _source

from neuron_agent.data_gateway import valuecheck
from neuron_agent.data_gateway.executor import Rows
from neuron_agent.data_gateway.validator import validate

# A maintainer's own path on their own machine, not untrusted input.
run_path, database = Path(sys.argv[1]), sys.argv[2]
run = json.loads(run_path.read_text())  # NOSONAR
catalog = _source(database).catalog()
changed = []
with psycopg.connect(make_conninfo(os.environ["D"], dbname=database), autocommit=True) as admin:
    for unit in run["units"]:
        if unit["status"] != "ok" or not unit.get("sql") or unit.get("verified_query"):
            continue

        def run_as(sql: str, limit: int, user: str = unit["user"]) -> Rows | None:
            verdict = validate(sql, catalog, max_rows=limit, source_id="acme")
            if verdict.sql is None:
                return None
            rows = qs.run_as(admin, user, verdict.sql)
            return Rows(columns=["x"], rows=[list(r) for r in rows], truncated=False)

        if (
            valuecheck.check_literals(unit["sql"], catalog, run_as)
            is valuecheck.Outcome.NOT_IN_DATA
        ):
            changed.append((unit["qid"], unit["user"]))
            unit.update(status="no_answer", reason_code="not_in_data", rows=[], replayed="DG-01.18")
run_path.with_name("run-replayed.json").write_text(json.dumps(run, indent=1, sort_keys=True))
print(len(changed), changed)
