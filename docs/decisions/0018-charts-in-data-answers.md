# ADR 0018: Charts in data answers

## Status

Accepted (2026-12-21, owner approval), including decision 2: the cited rows are stored with the
answer. Being built as a proof of concept on `claude/chart-poc`, in the three pull requests below.
The owner deferred "charts and SQL workspace" on 2026-12-20 and asked, on 2026-12-21, for this
proof of concept with the ADR amendments it needs.

[ADR 0019](0019-model-chosen-flint-charts.md) (Accepted 2026-12-21) lets the model choose
charts with Flint. Decision 3 becomes the fallback, decision 6 drops "charts chosen or
specified by the model" and "Flint", and the rejection of Flint below is replaced.

The amendment at the end, "uploaded tables" (Accepted 2026-12-24), adds decision 3's rule charts to
answers from uploaded spreadsheets.

Charts depend on the Data Gateway, which is off by default and not released (ADR 0016, D43). The
charts are therefore off by default and experimental too: they appear only on an answer that cites
a gateway result.

This ADR would amend:

- **ADR 0016:** decision 10's "Deliberately not built" list, and its amendment "data citations on
  the answer", where the result cells are never sent.
- **ADR 0005:** decision 4, where the `final` payload grows by one optional field.
- **ADR 0010:** decisions 3, 7 and 8.

Each of those ADRs carries an amendment note that points here.

It replaces the plan in
[`CHART_GENERATION_DECISION_AND_HANDOFF.md`](../research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md)
(2026-11-12) where the two differ:

- **Flint:** that proposal made Flint the first renderer; this ADR does not use Flint.
- **Where rows reach the browser:** that proposal sent them on the `final` event as a new field;
  this ADR sends them on the data citation.
- **Chart format:** the proposal's server-side chart contract waits until the model proposes
  charts.

## Context

- **What a data answer shows today.** It cites its query: the SQL, the role it ran as, the trust
  label and the row count (DG-02.03). It does not show the rows. A user asking "headcount by
  department" reads the numbers in prose, and cannot see the table or a chart of it.
- **The rows already exist in the run.** `data_ask` and `data_query_metric` keep each `ok`
  envelope in the tool message's artifact, which the model never sees. The cells are already
  there for the numeric check (`values`, DG-02.04). The gateway bounds them: at most 50 rows,
  12,000 bytes, and 256 characters per cell (`data_gateway/envelope.py`). Masked columns arrive
  masked.
- **Evidence for the design:**
  - **Proposal (2026-11-12).** It chose a Neuron-owned chart contract, rules before the model,
    and no MCP chart server, no backend images and no generated code.
  - **Research report (2026-12-20).** It compared Flint against Vega-Lite, ECharts, Plotly and
    others, and studied how 14 products show charts in chat.
  - **Browser check (2026-12-21,
    [`CHART_CSP_BROWSER_CHECK.md`](../research/data-analytics/CHART_CSP_BROWSER_CHECK.md)).** It
    ran under the exact headers of `scripts/web_headers.py`:
    - Vega-Lite with `vega-interpreter` renders with no CSP violation, at 278 KB gzipped.
    - Default Vega is blank, because `eval` is blocked.
    - ECharts' default tooltip loses its styles.
    - Flint adds 1.2 to 1.4 MB gzipped, and its interactive tooltip injects a `<style>` element
      the policy blocks.

## Product requirement

A signed-in user who gets a data answer sees the rows that answer rests on, as a table. They also
see a chart when the result's shape has an obvious one: a trend over time, or a measure by
category. Every number in the table and the chart is the gateway's, never the model's.

## Decisions

1. **The rows travel on the data citation.**
   - `DataCitation` gains an optional `result`, holding `columns`, `rows` and `truncated`.
     - `columns` lists each column's `name`, `type` and `masked`.
     - `rows` holds the cells.
   - The server copies `result` from the run's tool artifact when it keeps the citation. Like
     every other citation field, it never comes from the model.
   - So it reaches the HTTP response, the stream's `final` event and thread history wherever
     data citations already go. There is no new event type and no new endpoint.
   - The gateway's bounds apply unchanged: 50 rows, 12,000 bytes, 256 characters a cell.
   - Masked columns keep the gateway's masked values and are never charted.
2. **Stored with the answer.**
   - Thread history holds the cited rows, as it already holds the answer text that quotes them.
     Thread deletion and `APP_THREAD_RETENTION_DAYS` remove them with the rest of the
     checkpoint.
   - A reopened conversation shows the same table and chart the user saw. It does not re-run
     the query.
3. **Charts are chosen by rules, in the browser, from column types.** The model is not asked
   and writes no chart spec. Only two shapes are charted:
   - **Line.** One `date` or `timestamp` column, plus one to four `number` columns, with at
     least two rows.
   - **Bar.** One `string` column plus one `number` column, with two to 50 rows. Bars are drawn
     in the result's order.

   Any other shape, and any result with a masked column in those roles, shows the table only.
   A truncated result is charted with the note "first N rows".
4. **One renderer: Vega-Lite, safe under the content security policy.**
   - Neuron's code builds the Vega-Lite spec from the rule's choice. Cells go in only as
     `data.values`; no expression, URL, image mark, HTML or theme comes from data or the model.
   - It is rendered with `vega` and `vega-lite`, parsed with `ast: true` and evaluated by
     `vega-interpreter`, with the SVG renderer.
   - Tooltips use Vega's default handler, which sets a `title` attribute. `vega-embed` and
     `vega-tooltip` are not used, because they inject styles.
   - The three packages are lazy-loaded, so a user who never sees a chart never downloads them.
     The chunk must stay under 300 KB gzipped.
   - The content security policy does not change.
5. **The table is always there.**
   - Each cited result has a Chart and Table switch, and Table is the default whenever there is
     no chart.
   - The table is the accessible alternative. The chart's SVG gets an `aria-label` that names
     its type, its columns and its row count.
   - axe runs on both views.
6. **Not built.** Each of these needs its own decision:
   - charts chosen or specified by the model;
   - Flint, ECharts or any second renderer;
   - drill-down, filtering, cross-filtering and pinned charts or dashboards;
   - export (PNG, CSV);
   - charts over uploaded tables (`query_table`);
   - server-side chart images.

## Consequences

- **Exposure.**
  - The browser now receives up to 50 rows per cited result. Those rows were already sent to the
    model provider, which reads every tool reply. They come from a query run under the user's
    own mapped database role.
  - Nothing reaches a party that did not already have it. The user's own screen and thread
    history gain the rows.
- **Storage.** Checkpoints grow by at most 12 KB per cited result. Stored rows are the values at
  answer time, not live data; the citation's SQL is how to get current values.
- **Untrusted labels.**
  - Category labels are database values and untrusted. Vega draws them as SVG text and as `title`
    attributes, never as HTML.
  - ADR 0010's UI security test set gains hostile chart payloads: script tags, `javascript:`
    strings, bidirectional text and 256-character cells in labels, run under the deployed
    headers.
- **Dependencies.** The web app gains `vega`, `vega-lite` and `vega-interpreter`, all BSD-3-Clause
  and maintained by the Vega project, which began at the University of Washington's Interactive
  Data Lab. All three are well past the 90-day rule; `vega` was first published in 2013. Vega had
  XSS advisories in 2025, all through expressions written into a spec. Here no expression ever
  comes from data or the model, and versions are pinned at or after the fixes.
- **Contracts.**
  - `DataCitation.result` is optional and additive, so older clients ignore it. `final` keeps
    protocol version 1.
  - The gateway contract is unchanged.

## Alternatives rejected

- **Flint as the renderer or the chart contract.**
  - It adds 1.2 to 1.4 MB gzipped, against Neuron's whole bundle of about 190 KB.
  - Its interactive tooltip breaks under the deployed policy.
  - Issue #129 (unescaped SVG values) is open.
  - Its measured edge over direct Vega-Lite is 0.4 to 0.6 points out of 20 on charts that a
    50-row result does not need.
  - Kept as a possible build-time or server-side compiler if the model ever proposes charts.
- **ECharts first.** It renders under the policy with plain-text tooltips, but its full build is
  372 KB gzipped, and its options can hold functions. It stays the fallback if Vega is ever
  dropped.
- **Model-written chart specs.** Structured output allows two retries and 2,000 output tokens.
  Rules cover the two shapes asked for here with no model call.
- **A new stream event or endpoint for rows.** The data citation already carries the rest of the
  result's facts to every surface.
- **Re-running the query when a conversation is reopened.** It costs a gateway call per view, may
  show numbers that differ from the answer's text, and needs a new route.
- **Server-rendered images.** Markdown does not load images, and images have no table alternative
  or hover.

## Proof of concept

Three pull requests, each under 400 lines of code and tests, from `claude/chart-poc`:

1. **Backend.**
   - `DataCitation.result` filled from the artifact.
   - Tests:
     - the cells come from the artifact, never the model;
     - the bounds hold;
     - masked columns are flagged;
     - a refused or uncited result carries nothing.
2. **Web, no chart library yet.**
   - The result table on the data card, behind a "Rows" toggle like the SQL one.
   - The chart rules as a pure function, with a test for each shape.
3. **Web, chart.**
   - The Chart and Table switch, shown when the rules choose a chart.
   - The lazy Vega renderer.
   - A Playwright test under the deployed headers that fails on any CSP violation.
   - The hostile-payload set, axe on both views, and the chunk-size check.

Done when every acceptance criterion in decisions 1 to 5 has a passing test, and one recorded
local run, on the Acme or HR demo source, shows a line chart, a bar chart and a table-only answer.

## Amendment: uploaded tables (2026-12-24)

**Status.** Accepted (2026-12-24, owner approval), including decision 3.

**Why.** Questions about uploaded spreadsheets are released (v1.4.0) but answer in prose only,
while charts exist only behind the Data Gateway, which is not released (D43). A user who uploads a
CSV and asks "units by region" gets sentences, not the rows or a chart.

This amends decision 6 above and ADR 0019 decision 6 ("charts over uploaded tables" leaves both
"not built" lists, for rule charts only), and ADR 0014's amendment "tables" (what a table citation
carries).

1. **The rows travel on the document citation.** `Citation`, not `DataCitation`, gains an optional
   `result` with decision 1's shape. An uploaded table has no gateway, role or trust label, so a
   data citation would have to invent them. Only a `query_table` citation has a `result`.
2. **The rows are the tool's, never the model's.** `query_table` keeps them in its artifact, and
   the citation check copies them from there.
   - They are at most the rows the model was shown (its reply is capped at 12,000 characters), and
     at most 50 rows, 50 columns and 256 characters a cell. A cut is marked `truncated`. A wider
     result has no `result`; its citation stands.
   - An integer of 2^53 or more is sent as text, since a JavaScript number would change it.
   - SQLite reports no column types, so code reads them from the values: `number`, `date` (every
     value a real `YYYY-MM-DD` day), `null`, else `string`. A month such as `2026-03` is a
     `string`, so it is drawn as bars.
   - Nothing is `masked`: uploads have no masking.
   - The model writes the SQL, so a literal or alias in it can put its own text in the rows. The
     system prompt check (ADR 0003 addendum) therefore reads them too, along rows and down
     columns. On a hit the rows are dropped and audited; the answer and its citation stand.
   - The query travels with them, as `Citation.sql` (added 2026-12-24 at the owner's request), and
     the card shows it behind an "SQL" button. It is the statement that ran, copied from the tool
     call's arguments. It is set only with `result`, gets the same prompt check, and is stored
     and hidden with the rows (decision 3): its literals can hold the file's text. The card marks
     and removes long blank stretches, which could push a filter out of sight.
3. **Stored with the answer, shown only while the caller may read the document (owner decision,
   2026-12-24).** The rows stay in thread history until the thread is deleted or expires, as in
   decision 2 above. Unlike a gateway result's, they are checked again each time they leave the
   server:
   - Thread history and the data export ask, once for each page of a thread, which cited
     documents are live and in a base the caller may read now, with the roles in their current
     token. Every other document's `result` is sent as `null`. The answer and its citation stay.
   - The answer itself, in the response and the stream's `final`, gets the same check just before
     it is sent. A run that waited for an approval may have read the rows days earlier.
   - It needs `knowledge:read`, as opening a passage does. If the check fails, or knowledge is
     off, the rows are hidden and the conversation is still shown.
   - *What stays.* Hidden rows remain in the database until the thread is deleted or expires, and
     show again if access returns. The answer's text keeps the figures it quotes. A page already
     open in a browser keeps what it shows until it is loaded again.
   - *Rejected.* Never checking again (the first draft): a user could see up to 50 rows after
     losing access. Storing only the query and running it again: a new route and a query per view.
   - *Accepted.* The rows are a query's result, and the model writes the query. It can put its own
     words or numbers in one (`SELECT 'North', 999`), so a hidden instruction in a file could
     produce a false table. The card therefore says "Calculated from" the file, and does not claim
     to show the file's own rows, and the SQL is there to check it against (decision 2).
4. **Charts by decision 3's rules only, with the same renderer and table.** The model does not
   choose charts for uploads: `make_chart` still takes only a gateway `query_id`.
5. **A chart's text is checked for the system prompt too.** The model writes a `make_chart`
   chart's title, subtitle and labels (ADR 0019), so the check in decision 2 also reads them. On a
   hit the chart is dropped and audited, and the rows stay, so the rule chart or table shows.
6. **Not built:** Flint charts for uploads, a check of the answer's numbers against the rows
   (DG-02.04 covers gateway results only), joins across tables, pinned charts and dashboards.

**Consequences.** No new tool, setting, endpoint, dependency or content security policy change.
`Citation.result` is optional and `citation_schema_version` stays 1. Nothing new reaches the model
provider. File names, column names and cells are user text: the client shows them as text through
`displaySafe`. It applies wherever `query_table` is on; there is no separate switch.
