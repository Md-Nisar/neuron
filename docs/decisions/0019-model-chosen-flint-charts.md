# ADR 0019: Model-chosen interactive charts with Flint

## Status

Accepted (2026-12-21, owner approval). The owner asked for it on 2026-12-21: "let the model
choose charts, because our agent is not a charting or visualisation tool", and for Flint's
interactive charts because Microsoft maintains Flint. On accepting it, the owner asked for one
setting to switch between Neuron's own Flint server and Microsoft's hosted endpoint
(decision 3). The proof of concept is built on `claude/chart-poc`.

Charts stay behind the Data Gateway, which is off by default and not released (ADR 0016, D43).
So this ADR's charts are off by default and experimental too.

This ADR amends:

- **ADR 0018:**
  - Decision 3 (charts chosen by rules) becomes the fallback.
  - Decision 6 drops "charts chosen or specified by the model" and "Flint" from its not-built
    list.
  - Its rejection of Flint as a renderer is replaced by decision 5 below.
- **ADR 0009, decision 5 and its amendment "approval after untrusted data":** one named
  exception for the Flint server, which Neuron runs itself (decision 3).

Evidence:
[`FLINT_MCP_SPIKE.md`](../research/data-analytics/FLINT_MCP_SPIKE.md) (2026-12-21) records
`flint-chart-mcp` 1.2.2, run locally and probed over MCP.

## Context

- **What ships now (ADR 0018, PRs #853 to #856).**
  - A data citation carries its rows.
  - The browser draws a line or bar chart when rules over the column types allow one, with Vega-Lite
    under the unchanged security policy, and always offers the table.
  - Only two shapes are charted, and interaction is limited to a hover title.
- **What the owner wants.**
  - The chart chosen to fit the question, from Flint's catalogue of chart types.
  - Flint's interactions: highlight, legend focus, brush, zoom and filters.
  - Neuron should not grow its own charting logic.
- **What Flint offers (spike).**
  - An official MCP server, `flint-chart-mcp`, MIT-licensed.
  - Tools: `show` (an MCP Apps card), `render_chart` (PNG or SVG), `compile_chart` (a native
    Vega-Lite, ECharts or Chart.js spec), `validate_chart`, the chart-type and interaction-preset
    catalogues, and "skills": instructions that teach a model to write Flint's chart input,
    `ChartAssemblyInput`.
  - It needs no model key. It renders in process with `resvg` and canvas, with no headless
    browser.
- **What the spike found.**
  - **Local files.** By default the server reads any local `.json`, `.csv` or `.tsv` file a spec
    names in `data.url`. `--disable-file-reference` turns that off, and the spike confirmed it.
  - **Labels inside expressions.** Flint writes data labels into Vega `labelExpr` expressions as
    quoted strings. A label crafted to break out of the quotes stayed a string, and the
    expression called only `indexof` and `toString`.
  - **Interactions live in the browser runtime, not in the compiled spec.** `compile_chart`
    accepted an `interaction_spec` but emitted no `params`. They are added by
    `flint-chart/interactive/vegalite` when the chart is mounted. So interactive charts need
    Flint's browser runtime, which a server-side compile alone cannot provide.
  - **Runtime size and DOM writes.**
    - `flint-chart/vegalite/interactive` is about 614 KB gzipped, as published and before
      bundling.
    - It writes tooltips with `innerHTML`, through a vendored `vega-tooltip` with a `sanitize`
      option.
    - It injects two `<style>` elements, one for tooltips and one for the range-filter preset.
      The filter's is skipped if an element with its id, `flint-filter-styles`, exists.
- **Existing rules that apply.**
  - ADR 0003: tools are read-only and allow-listed.
  - ADR 0009: MCP only over Streamable HTTP, pinned tool definitions, text-only results, and
    approval for `read` MCP tools after untrusted data.
  - ADR 0010: the deployed content security policy allows no inline style and no `eval`.

## Decisions

1. **The model chooses the chart, through one Neuron tool.**
   - The tool is `make_chart(query_id, chart)`. `query_id` names a data citation of this run.
     `chart` is Flint's `ChartAssemblyInput` without `data`: chart type, encodings by column
     name, chart properties, `field_display_names`, and an optional `interaction_spec` with
     presets.
   - It is a built-in, `read`-class tool. It reaches the model only when the Data Gateway is
     on and the run has cited a result.
   - It is optional. A data answer without a model chart keeps ADR 0018's rule chart and table.
2. **The model never supplies data, and every chart reflects a cited result.**
   - The tool fills `data.values` from that citation's stored rows (ADR 0018 decision 1),
     server-side.
   - A `query_id` the run did not cite is refused.
   - Encodings must name the result's columns.
   - Masked columns may not be encoded.
   - Any `data`, `url`, `format` or file field in `chart` is refused, not stripped.
3. **Flint runs as a sidecar that Neuron operates. One setting can switch to Microsoft's
   hosted endpoint.**
   - **The setting.** `APP_FLINT_ENDPOINT` is one of:
     - `self`: Neuron's sidecar at `APP_FLINT_URL`, which must be set, and must use https in
       production, as the document parser's URL must (every cited result's rows go to it);
     - `hosted`: Microsoft's endpoint, `https://flint.data-formulator.ai/mcp`, fixed in code
       and not configurable;
     - `off` (the default, as for the Data Gateway): no model charts, so ADR 0018's rule
       chart is shown.
   - **Guard on `hosted`.** It sends each cited result's rows (up to 50 rows of the user's
     data) to a service Neuron does not run.
     - Settings validation refuses `hosted` in staging and production.
     - At start-up, Neuron logs a warning naming the endpoint.
     - Each chart call records `flint_endpoint` in its audit event.
     - Pins, the size cap and the timeout apply unchanged. If Microsoft's server changes a
       tool definition, the tool is not registered and `make_chart` returns
       `chart_unavailable`.
     - The ADR 0009 exception below covers `self` only. With `hosted`, the run's data still
       goes out without per-call approval, because the setting is the operator's consent,
       given once.
   - **The sidecar.** `flint-chart-mcp` runs pinned to an exact version as its own container, `neuron-flint`:
     - `--transport http`;
     - `--disable-file-reference`;
     - `--backends vegalite`;
     - `--allowed-hosts` and `--allowed-origins` set to the agent's address.
   - It has no outbound network, no credentials and no volumes.
   - Neuron talks to it with its existing `mcp` client (ADR 0009 decision 5's code), over
     Streamable HTTP at `APP_FLINT_URL`, with pinned tool definitions. Only `validate_chart`,
     `list_chart_types`, `list_interaction_presets` and `get_flint_skill` are used.
   - **ADR 0009 exception.** These calls are not model-facing MCP tools. They carry only cited
     rows, which the model already saw, to a process Neuron runs on its own network (`self`).
     So the
     approval-after-untrusted-data rule does not apply to them. Every other MCP rule does: pins,
     text-only results, size cap, timeout, and a fresh connection per call.
4. **Flint checks the chart, and Neuron decides.**
   - `make_chart` calls `validate_chart`. Flint's errors and its "what to fix" report go back to
     the model as the tool result, so it can correct the chart. At most two attempts are
     allowed per citation.
   - Neuron then applies its own checks to the model's `chart`:
     - a JSON size cap;
     - an allow-list of keys;
     - chart types from Flint's catalogue, minus maps and any type that loads external data;
     - no theme objects, only preset ids;
     - text fields (titles, notes, display names) passed through the server's
       `display_safe` rules and capped in length.
   - A chart that passes is stored on the citation as `chart`, next to `result`. It is stored
     with the answer, like the rows (ADR 0018 decision 2). The stored chart comes from the
     validated tool call, never from the model's final answer.
   - The model gets one optional skill tool, `chart_guide(topic)`. It returns Flint's pinned
     `chart` and `interaction` skill text and the type catalogue. Its output is checked against
     a SHA-256 pin like any MCP result.
5. **The browser draws with Flint's interactive runtime, under the unchanged security policy.**
   - The web app lazy-loads `flint-chart`'s Vega-Lite interactive runtime and mounts the stored
     `chart` with the citation's rows. Vega is evaluated by `vega-interpreter` (`ast: true`):
     no `eval`.
   - Flint's two injected styles ship instead as one same-origin stylesheet. Elements with the
     ids Flint checks are present before any chart mounts, so it injects nothing.
   - If Flint cannot be configured to inject nothing, this decision fails and charts stay on
     ADR 0018's renderer. `style-src` does not gain `'unsafe-inline'` or a hash for this.
   - Tooltips must escape HTML. A Playwright test under the deployed headers is the gate. It
     uses hostile labels, titles and display names (markup, `javascript:` strings,
     bidirectional text, 256-character cells) and fails on any CSP report, page error,
     injected element or `javascript:` link.
   - The chart sits in a `role="img"` wrapper, as in ADR 0018. The Chart/Table switch and the
     table stay. Legend-click and keyboard behaviour get an axe pass.
   - Text cells are passed through `displaySafe` before Flint mounts them, so bidirectional
     and invisible characters cannot reorder or hide a label (browser gate finding 1).
   - Size budget: the Flint chunk is lazy and must stay under 800 KB gzipped (raised from
     700 KB by the owner on 2026-12-21, after the browser gate measured about 750 KB). ADR 0018's Vega
     chunk is dropped if Flint carries its own Vega, so the two are not both shipped.
6. **Not built.**
   - Flint's `show` card (MCP Apps, an iframe). Neuron is not an MCP Apps host, and the card
     would need `frame-src` and its own script policy.
   - Boards and dashboards.
   - Charts over uploaded tables (`query_table`). ADR 0018's amendment "uploaded tables"
     (Proposed 2026-12-24) adds rule charts there, not Flint's.
   - Server-rendered PNG or SVG.
   - The ECharts and Chart.js backends.
   - The hosted endpoint in staging or production.

## Consequences

- **Exposure.**
  - With `self`, cited rows go to one more process, `neuron-flint`, inside Neuron's
    deployment. Nothing leaves it, and nothing new reaches the model provider: the model
    already read the rows.
  - With `hosted`, cited rows go to Microsoft's Flint service. Development and test only, as
    an explicit operator choice.
  - The browser receives the model's chart choice, which is untrusted text in titles and
    notes. Injected text in a result can shape the chart, such as its emphasis or its title.
    It cannot change the numbers, which come from the citation.
- **Security surface.**
  - A Node sidecar, with about a dozen direct dependencies, including native `@napi-rs/canvas`
    and `@resvg/resvg-js`.
  - A browser runtime that uses `innerHTML` for tooltips.
  - Both are pinned and covered by the dependency checks. The Playwright gate guards the
    browser side.
  - ADR 0018 recorded Flint issue #129 (unescaped SVG values). Its state must be rechecked
    before PR 3.
- **Cost and latency.** One tool call per chart, plus `validate_chart` (milliseconds,
  in-process). A failed chart costs a second call at most. The model's context grows by the
  `chart_guide` text when it is used.
- **Operations.** One more container, with a health check. With `neuron-flint` down,
  `make_chart` returns `chart_unavailable` and the rule chart is shown.
- **Dependency maturity.** Flint 1.0 was released on 2026-10-19 and 1.2.2 on 2026-12-16. It is
  young: pin exact versions and re-run the spike on every upgrade.
- **Contracts.** `DataCitation.chart` is optional and additive, and `final` keeps protocol
  version 1.

## Alternatives rejected

- **The hosted endpoint as the default, or allowed in production.** It sends cited rows to a
  third party. It is kept behind `APP_FLINT_ENDPOINT=hosted` for development and comparison
  only.
- **Exposing Flint's MCP tools to the model directly** through `APP_MCP_SERVERS`.
  - Every call after a data result would need approval (ADR 0009 amendment R2).
  - The model would pass the data itself.
- **Server-side compile, drawn with ADR 0018's Vega renderer.** It keeps the policy simplest,
  but loses Flint's interactions, which the compiled spec does not contain.
- **Server-rendered PNG.** No interaction, hover or table alternative.
- **The MCP Apps `show` card in an iframe.** Neuron is not an MCP Apps host, and the card would
  need a framing and script policy of its own.
- **Model-written Vega-Lite.** It would mean Neuron owning a charting vocabulary, which the
  owner asked to avoid. Flint's validator and skills are the point.

## Plan

Each pull request is under 400 lines of code and tests, on `claude/chart-poc`.

1. **Browser gate first.** Done on 2026-12-21: it passed
   ([record](../research/data-analytics/FLINT_BROWSER_GATE.md)). The bundled runtime measured
   about 750 KB gzipped. The owner raised decision 5's budget to 800 KB.
   - Mount a hand-written Flint chart with hostile labels under the deployed headers, using
     the runtime from decision 5.
   - Prove there are no injected styles, the tooltips are escaped, axe is clean, and the chunk
     is within budget.
   - If this fails, stop and report: decisions 1 to 4 are not built.
2. **Sidecar.**
   - The `neuron-flint` container and its local Compose service, with pins and a health
     check.
   - A client that calls `validate_chart`, using the existing `mcp` code.
   - `APP_FLINT_ENDPOINT` (`self`, `hosted`, `off`), with settings validation refusing
     `hosted` in staging and production, and tests for each value.
   - Tests use a recorded fake for offline runs.
   - Done on 2026-12-21. `APP_FLINT_ENDPOINT` defaults to `off`, as the Data Gateway does,
     so existing configurations are unchanged. `self` needs `APP_FLINT_URL`, with https in
     production as for the document parser; the local stack's sidecar serves plain http on
     its internal network, so production needs a TLS terminator or mesh in front of it.
     - Checked against flint-chart-mcp 1.2.2: the pin matched, and the client returned a
       valid verdict, an invalid one with Flint's report, and an error reply.
     - The image ran read-only as a non-root user on an internal network, answered MCP, and
       could not reach the internet.
     - Security review: no high findings. Redirects are now refused explicitly; the
       container has process, memory and CPU limits.
3. **Tool.**
   - `make_chart` and `chart_guide`, wired through the `add-tool` checklist.
   - Data filled from the citation, Neuron's checks, two attempts.
   - Storage on the citation, plus security tests for every refusal in decisions 2 and 4.
   - From the step 2 review: allow-list `chart`'s keys and cap its size before the call, and
     never send a file-reference key, even though the sidecar refuses them. Flint's report
     reaches the model framed as untrusted text and taints the run.
   - Done on 2026-12-21 (`tools/charts.py`). `chart_guide` was not built: the tool's
     description carries the common types and an example, and Flint's report says what to
     fix. Step 5's recorded run decides whether the model needs it. `options` and `updates`
     are refused for now (free-form; `updates` can set data), and so are interaction options
     and ids. Step 4's renderer still treats the stored chart's text as untrusted.
4. **Web.**
   - Draw the stored chart with Flint, falling back to the rule chart and then the table.
   - Hostile-payload Playwright set.
   - Done on 2026-12-21 (`web/src/features/chat/flintChart.ts`, `ResultView.tsx`).
     - The browser checks the stored chart against decision 4's rules again
       (`web/src/lib/stream/flintChart.ts`) and drops a chart that fails, not the citation.
     - Columns go to Flint under fixed field names (`f0`, `f1`, ...), with each column's own name
       as its display name, so a column named `a.b` is never a field path. Masked columns are left
       out and every text goes through `displaySafe`.
     - Flint carries the same Vega 6.4.3 as ADR 0018's renderer, so the two share one Vega
       chunk, which the rule chart still uses. Drawing a Flint chart loads about 740 KB gzipped:
       Flint's runtime, its interactive chunk and that Vega chunk. Map topologies stay in their
       own chunks and never load, since maps are refused.
     - The chart sits hidden from assistive technology in the `role="img"` wrapper, with the
       table as its text alternative, as decision 5 says. Flint makes its container a tab stop
       so Escape can clear a selection, so the renderer takes it out of the tab order after
       mounting, and keyboard targeting is off. Keyboard users read the table.
     - `context-menu` is refused by the server and the browser: it lists host actions, and the
       app has none.
     - Security review: no high findings. Fixed: `null` display names or semantic types now
       refused in the browser as on the server; `sortBy` naming a column is mapped to the fixed
       field names like `field`; keys a JavaScript object already has (`__proto__`,
       `constructor`, ...) and numbers beyond ±1,000,000 are refused on both sides; focusable
       elements Flint adds after mounting are kept out of the tab order. Not done: channel names
       are not allow-listed against Flint's catalogue, and a chart the browser drops is not
       counted anywhere.
     - The Playwright test draws a bar chart over hostile rows under the deployed headers. It
       checks the escaped tooltip, click-highlight, a masked column left out, no `<style>`
       element, no CSP report, no injected element and no axe violation. A chart the browser
       refuses keeps the rule chart.
     - Not yet seen: a chart from a real model. With Flint's `inspect` preset no hover tooltip
       appeared in a trial run; what that preset shows instead was not checked.
5. **Recorded local run** on the HR demo source, with a model on the NVIDIA free tier. Three
   questions: one where the model picks a chart, one where it adds an interaction, and one
   table-only.
   - Done on 2026-12-21 ([`FLINT_RECORDED_RUN.md`](../research/data-analytics/FLINT_RECORDED_RUN.md)).
     In the third take all three answers were right. Both charts drew with Flint, with
     click-highlight, and the table-only question drew none.
   - The first two takes found that the model would not nest its chart in one `chart` object.
     `make_chart` now takes the chart's parts as its own arguments and reads an object sent as
     JSON text. The parts are rebuilt into one chart before decision 4's checks. Arguments
     refused before the tool runs no longer use up an attempt.
   - `chart_guide` is not needed on this evidence.

Done when every decision has a passing test and the recorded run exists.
