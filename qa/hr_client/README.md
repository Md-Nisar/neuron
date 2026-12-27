# HR client onboarding and agent assessment

Scripts that onboard one test client, fill a separate HR database and document repository with
synthetic records, and test Neuron's agent as nine HR personas. Results are in
[`REPORT.md`](REPORT.md) and [`results.xlsx`](results.xlsx).

All people are invented. IDs, designations, grades and reporting lines of the first ten employees
come from the client's employee list; their names do not, because this repository is public.

| File | What it does |
| --- | --- |
| `spec.py` | The one description of tables, relations, metrics and persona access |
| `dataset.py` | Builds the records. The same input always gives the same data |
| `load.py`, `verify_data.py` | Create the HR database with row-level security; check integrity and access |
| `documents.py`, `documents_index.py` | Write the PDF, DOCX, XLSX, CSV and MD files; list who may read what |
| `personas.py`, `stack.py` | Roles and permissions; settings files for the local processes |
| `onboard.py` | Users, company, invitations, knowledge bases, uploads, sharing |
| `access_checks.py` | Permission checks over the API, without the model |
| `scenarios.py`, `assess.py` | The test cases; asks them, grades them, scans for leaks |
| `review.json`, `report.py` | The reviewer's reading of the answers; builds the workbook |

Each script's first lines give its command. They need a local Postgres with pgvector, Keycloak, an
embedding server, a model key, and a runtime directory (`HR_RUN`) outside the repository, which
holds passwords and must not be committed.
