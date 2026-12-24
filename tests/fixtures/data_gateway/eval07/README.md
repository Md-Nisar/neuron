# EVAL-07: what preparing a database is worth

The trial of the Data Gateway on data it was not built with: four databases, 116 test questions
with known answers, each asked of the bare source and of the prepared one. Everything here was
frozen before a model answered a test question.

| Item | Value |
| --- | --- |
| Data | BIRD's training databases (CC BY-SA 4.0): `works_cycles` (a bicycle maker's ERP), `public_review_platform`, `retails` (TPC-H, 4.4 million order lines), `chicago_crime`. The four with the most questions among those too large for EVAL-05, so no earlier set used them |
| Questions | `cases.json`: 116. `practice.json`: 60 others, for writing the preparation |
| Usable question | The translated gold query returns the same 1 to 50 rows in PostgreSQL as in SQLite |
| `*.bare.ossie.yaml` | The schema only: nothing certified |
| `*.prepared.ossie.yaml` | What a data owner adds: descriptions, synonyms, and the values of short category fields. Written from the data, BIRD's column notes and the practice questions |
| `cases.json` SHA-256 | `27292da707e43c4d48ca7cd63c03bcffae3749ce7e6877bf682c6e3881469fbc` |

Build it with `scripts/build_eval07.py`, run it with `scripts/run_eval07.py`.

## Rules, set before the run

Engine: the built-in baseline with `nvidia/nemotron-3.5-super-vl-120b-a12b`, reasoning off,
chosen on the practice questions: `nemotron-3-ultra-550b-a55b`, used by earlier sets, is no longer
served to this account (404 on 2026-12-24).

1. Three arms per question: `bare`, `prepared`, and `hinted` (bare, with BIRD's own hint added to
   the question) for reference only.
2. Pass mark, on the prepared arm and the audited questions: at least 80% correct and at most 5%
   wrong.
3. Preparation is worth it if the prepared arm gains more questions than it loses, exact McNemar
   p < 0.05.
4. BIRD has wrong answer keys. After the preparation was frozen and before any model answered,
   every test question was read against its gold query. `audit.json` lists those left out of the
   audited count, with the reason: the key is wrong (`key`), or the question has another fair
   reading that gives a different answer (`unclear`). No key was corrected. 34 are left out
   (18 `key`, 16 `unclear`), so 82 count.
5. Results are given for all 116 questions as well as for the audited ones.

Four questions drawn for the test had been read as practice in a first draft of the set. They
were removed (`SEEN` in the build script), which is why there are 116 and not 120.
