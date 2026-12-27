# HR agent evaluation

An evaluation of Neuron as a read-only HR assistant for a test company, Acme, in December 2026.
Start with [`REPORT.md`](REPORT.md). The gaps it found are tracked in
[issue #1020](https://github.com/Md-Nisar/neuron/issues/1020).

All people, names and HR records are made up. The report uses employee codes only; the generated
data and the recorded answers also contain made-up names.

| Path | What it is |
| --- | --- |
| `REPORT.md` | Scores, gaps, usability findings and recommendations |
| `results/results.xlsx` | Every question, answer, source, score and note, plus the inventories and permissions |
| `results/results.jsonl` | The recorded answers. The company was renamed to Acme after the run; nothing else was changed |
| `results/access.json`, `results/review.json` | The access checks; the reviewer's notes on answers |
| `rerun/` | The same questions asked again after the fixes: [`REPORT.md`](rerun/REPORT.md), and the same files as in `results/` |
| `scripts/` | Everything needed to build the setup again and rerun the tests |
| `demo/registers.py` | Adds four HR registers to the company workspace for the product demo. They were not part of the evaluation |

## Set it up again

You need Docker, [uv](https://docs.astral.sh/uv/), about 12 GB of disk, an `NVIDIA_API_KEY`, and
ports 5001, 5433, 8000, 8085, 8100 and 8180 free. The setup is for local use only: its database and
Keycloak administrator passwords are throwaway ones written in the scripts.

    export NVIDIA_API_KEY=...  HR_RUN=$HOME/hr-run
    evaluation/hr_agent/scripts/setup.sh up

This starts Postgres, Keycloak, a local embedding model and the document parser; creates the HR
database (120 employees, 27 tables); writes the 86 documents; starts Neuron; and creates the company,
its nine users and its knowledge bases. `stop`, `start` and `remove` do what they say.

`HR_RUN` holds the generated passwords (`secrets/users.json`), keys and logs. Keep it outside the
repository and never commit it.

To use the browser app, run `make web-install` once, then `make web-dev`, and open
http://localhost:5173. User names are listed in the workbook, for example `emp6.employee`.

## Run the tests again

From `evaluation/hr_agent/scripts`, with `HR_RUN` set:

    PY=../../../.venv/bin/python
    DSN="host=127.0.0.1 port=5433 user=neuron_owner password=owner-local-only dbname=client_acme_hr"
    $PY verify_data.py "$DSN"      # data integrity, and what each database role can read
    $PY access_checks.py           # access rules over the API; writes $HR_RUN/access.json
    $PY assess.py "$DSN" 1         # every question except K01 to K05, as pass 1
    $PY assess.py "$DSN" 1 K01 K02 K03 K04 K05    # the questions that need documents and data
    $PY assess.py "$DSN" 1 E01     # or only the questions you name

Answers go to `$HR_RUN/results.jsonl`. The free NVIDIA tier can start refusing calls partway through;
rerun the questions that ended in an error. `ASSESS_MODEL` set before `setup.sh up` picks another
NVIDIA model.

To build a workbook from new answers, put `results.jsonl`, `access.json` and a `review.json` (`{}` to
start) in a folder and run:

    uv run --no-project --with openpyxl==3.1.5 python report.py <that folder>

## The scripts

| File | What it does |
| --- | --- |
| `setup.sh` | Runs the steps below in order; starts and stops everything |
| `spec.py` | The one description of tables, relations, metrics and persona access |
| `dataset.py` | Builds the records. It always gives the same data |
| `load.py`, `verify_data.py` | Create the HR database with row-level security; check it |
| `documents.py`, `documents_index.py` | Write the PDF, DOCX, XLSX, CSV and MD files; list who may read what |
| `personas.py`, `stack.py` | Roles and permissions; settings for each local process |
| `onboard.py` | Users, company, invitations, knowledge bases, uploads, sharing |
| `access_checks.py` | Permission checks that need no model, apart from one greeting |
| `scenarios.py`, `assess.py` | The questions; asks them, grades them, scans for leaks |
| `report.py` | Builds the workbook |
