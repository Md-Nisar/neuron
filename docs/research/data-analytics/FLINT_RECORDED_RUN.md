# Flint charts: recorded local run (ADR 0019, step 5)

Date: 2026-12-21. Branch `claude/chart-poc`. Local evidence only; no hosted deployment.

## Setup

- HR demo source (Lumora, synthetic) behind the Data Gateway, the Flint MCP sidecar
  (flint-chart-mcp 1.2.2) on loopback, and the web app built from this branch, served with the
  deployed security headers. Sign-in through the local Keycloak.
- Model: `nvidia/nemotron-3.5-super-vl-120b-a12b` on NVIDIA's free tier, for the agent and the
  gateway's engine. The model first planned for the run answered 400 (degraded) on the day.
- The questions and the run script were frozen (SHA-256) before the first take. Each take is a
  fresh conversation in a real browser.

| # | Question | What it tests |
| --- | --- | --- |
| Q1 | Show voluntary resignations by department in 2026 as a chart. | The model picks a chart |
| Q2 | Chart the average engagement score by department, and let me click a department to highlight it. | The model adds an interaction |
| Q3 | How many active employees are in Engineering? | Table only, no chart |

## Result (take 3, after the fixes below)

| # | Answer | Correct | Chart |
| --- | --- | --- | --- |
| Q1 | CS 37, Sales 31, Eng 28, Mkt 6, Fin 3, People 2 | Yes | Flint bar chart, click-highlight |
| Q2 | People 81, Mkt 77, Eng 74, Fin 72, Sales 71, CS 61 | Yes | Flint bar chart, click-highlight, colour by department |
| Q3 | 310 | Yes (checked against the database) | None, as intended |

No CSP report and no `<style>` element in any take. Screenshots:
[Q1](assets/flint-run-q1.png), [Q2](assets/flint-run-q2.png), [Q3](assets/flint-run-q3.png).

The charts stored on the citations, as the model wrote them (Neuron added the rows):

```json
{"chart_spec": {"chartType": "Bar Chart", "title": "Voluntary Resignations by Department in 2026",
  "encodings": {"x": {"field": "department_name"}, "y": {"field": "voluntary_leaver_count"}}},
 "interaction_spec": {"interactions": [{"type": "click-highlight"}]},
 "field_display_names": {"department_name": "Department", "voluntary_leaver_count": "Voluntary Resignations"}}
```

```json
{"chart_spec": {"chartType": "Bar Chart", "title": "Average Engagement Score by Department",
  "encodings": {"x": {"field": "department_name"}, "y": {"field": "average_engagement"},
                "color": {"field": "department_name"}}},
 "interaction_spec": {"interactions": [{"type": "click-highlight"}]},
 "field_display_names": {"department_name": "Department", "average_engagement": "Average Engagement Score"}}
```

## Earlier takes, and what changed

Takes 1 and 2 ran the same frozen questions on the step 4 code. Every figure was right in both,
but only one of four chart requests drew with Flint; the others fell back to the rule chart.

| Take | Q1 | Q2 | Q3 |
| --- | --- | --- | --- |
| 1 | Chart refused (sorting instruction); rule chart | Flint chart, click-highlight | Gateway internal error, not answered |
| 2 | Chart refused (field error); rule chart labelled `column_0`, `column_1` | Arguments refused twice ("Field required"); rule chart | Same gateway error |

Diagnosis, from the refused arguments:

1. **The call's shape, not chart knowledge.** The model wrote valid Flint charts but would not
   nest them in one `chart` object: it put `chartType` at the top level, or sent `chart_spec` as
   its own argument holding JSON text. Fix: `make_chart` now takes `chart_spec`,
   `interaction_spec`, `field_display_names`, `semantic_types` and `theme_spec` as its own
   arguments and reads an object sent as JSON text (capped at the chart size limit before
   parsing). The parts are put back into one chart and pass the same checks as before.
2. **Refused arguments used up the attempts.** A call refused before the tool ran counted as one
   of the two attempts. Fix: only calls that reached the tool count.
3. **Gateway column names.** In take 2 the gateway returned `column_0`, `column_1`: it renames
   result columns that are neither schema columns nor semantic terms (by design,
   `data_gateway/envelope.py`). The model then charted those names, which is correct but
   unreadable. Take 3's queries kept readable aliases. Fixed after the run: the alias is still
   never shown, but such a column is now named by what it reads, from registry column names and
   function names only (`validator.labels`). Take 2's `d.name AS department` and
   `COUNT(e.employee_id) AS resignations` now come back as `name` and `count_employee_id`.
   A computed expression other than one aggregate of one column (`COUNT(*) + 1`,
   `COUNT(...) FILTER (...)`) still becomes `column_<n>`.
4. **Q3's gateway error** (takes 1 and 2) logged no detail and did not recur in take 3. Its
   audit record shows `internal` with no statement and no tables, so the engine step failed,
   before any SQL was checked. A failed model call logs `data_gateway_engine_failed`, and none
   was logged, so the likeliest cause is an engine reply that `parse` could not read: that path
   answered `internal` and logged nothing. It did not recur in a later attempt to reproduce it
   (three agent runs and eight direct engine calls on the same model, all correct). Fixed after
   the run, so a next occurrence can be told apart: an unreadable reply now logs
   `data_gateway_engine_unreadable` (why, its length, whether a thought was left open) and a
   reply the model did not end itself logs `data_gateway_engine_reply_ended` (`length` when cut
   at the token limit). Neither logs the reply's text, which can echo the question or values.

## Take 4, on the fixes above

Run on 2026-12-21 after the column name and logging fixes, same frozen questions, model and
headers. All three answers matched take 3: both charts drawn by Flint (Q2 with
click-highlight), 310 for Q3 with no chart, no CSP reports. The gateway logged no unreadable
reply; one `ask` call asked to clarify a term and the agent went on. Both charts used certified
term names (`department_name`, `voluntary_leaver_count`, `average_engagement`), so the new
column names were not needed in this take.

## Is `chart_guide` needed?

No, on this evidence. Once the arguments were flat the model wrote correct charts from the
tool's description alone, added the interaction when asked, and drew none for a single number.
Flint's report covers the cases it gets wrong. Three questions with one model is a small
sample: revisit if a broader run shows wrong chart types or fields.

## Not shown by this run

- After take 3, the security review led to three small changes, not re-run with the model:
  `NaN` and `Infinity` are refused, calls whose JSON text cannot be read no longer use up an
  attempt, and invalid arguments get fixed error text instead of pydantic's. Unit tests cover
  each.

- Other models, other sources, and chart types beyond bar charts.
- Click-highlight was not exercised in the recorded run; the Playwright test in step 4 covers it.
- The column name fix (point 3) was checked on the recorded statements and in tests, not in a
  new run with the model.
