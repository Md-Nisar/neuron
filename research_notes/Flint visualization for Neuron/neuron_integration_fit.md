# Neuron integration fit for a chart / visualization feature (Flint, Vega-Lite, ECharts)

Scope: codebase analysis of `/home/user/neuron` only (no web). All sources are repository paths with line numbers, read on 2026-12-20. "Source" links below are repo-relative paths. Note on provenance: one finding (the 2026-12-20 deferral of "charts and SQL workspace") comes from the user's Claude Code memory note `project_data_gateway_next_steps.md`, not from a repo file; it is flagged where used.

**Most important single finding:** Neuron already has a written, dated chart decision: `docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md` (2026-11-12, status "Research proposal. No code, configuration or ADR changes"). It evaluated Flint specifically and concluded "adopt Flint later, as the first optional renderer" behind "a neutral chart contract owned by Neuron, with swappable renderers", "about 75% confidence". The final report should build on, confirm or update that document rather than start from scratch. Several of its premises have since changed (the Data Gateway now exists in code, data citations and the explanation card shipped), and some still hold (no rows reach the browser; strict CSP).

---

## 1. Frontend: location, stack, rendering of messages, existing charts/tables

### Takeaway
The web app is `web/`: React 19.3 + TypeScript 6 + Vite 8 (Rolldown) + Tailwind 4 + shadcn/ui ("new-york", Radix, lucide). It has no chart library and no table renderer for result rows; answers render as sanitised Markdown plus server-built "cards" (Sources, DataCards) placed under the answer — which is exactly the pattern a chart component would follow.

### Cited Findings
- Dependencies (exact pins): `react`/`react-dom` 19.3.1, `react-markdown` 10.1.0, `radix-ui` 1.8.1, `lucide-react` 1.83.0, `class-variance-authority`, `clsx`, `tailwind-merge`, `tw-animate-css`. No chart, table-grid or D3 package — [web/package.json](web/package.json) lines 22-32.
- Dev toolchain: `vite` 8.3.7, `@vitejs/plugin-react` 6.3.0, `tailwindcss`/`@tailwindcss/vite` 4.3.3, `typescript` 6.0.3, `vitest` 5.1.2, `@playwright/test` 1.65.1, `axe-core` 4.14.1, `jsdom` 29.1.1; Node `>=22.22.0 <23`, npm 10.9.4 — [web/package.json](web/package.json) lines 5-9, 33-55.
- shadcn/ui config: style `new-york`, `rsc: false`, Tailwind CSS variables, base colour `neutral`, icon library `lucide` — [web/components.json](web/components.json). Installed UI primitives: alert, badge, button, card, collapsible, dialog, dropdown-menu, input, skeleton, textarea, tooltip, trace — `web/src/components/ui/`.
- Build splits vendor code into named lazy groups (`markdown`, `radix`, `icons`) via `rolldownOptions.output.codeSplitting.groups` — [web/vite.config.ts](web/vite.config.ts) lines 10-35. A chart renderer would naturally become another group / dynamic import.
- Current built bundle (from `web/dist`, may be stale): main `index-*.js` 379 KB raw / ~113 KB gzip; `markdown` 35 KB gzip; `radix` 35 KB gzip; `icons` 8 KB gzip; i.e. roughly 190 KB gzip of JS total (measured locally with `gzip -c | wc -c`).
- An assistant message renders, in order: `Steps` (tool-call trace), `Markdown` (answer text), `Thinking`, `Sources` (document citations), `DataCards` (data citations), skipped-tool badges, then `FeedbackBar` — [web/src/features/chat/ChatScreen.tsx](web/src/features/chat/ChatScreen.tsx) lines 121-140, 166. The message list is `role="log"` with `aria-live="polite"` (lines 370-372).
- Markdown rendering: `react-markdown` with no raw HTML, images never loaded ("an image URL is an exfiltration channel"), only absolute http(s)/mailto links — [web/src/features/chat/Markdown.tsx](web/src/features/chat/Markdown.tsx) lines 4-9, 41-47, 57-71. Consequence: a backend-rendered chart image or a Markdown image link would not display.
- Streaming: SSE client in `web/src/lib/stream/` (`client.ts`, `sse.ts`, `events.ts`, `state.ts`); event names fixed in [web/src/lib/stream/contract.json](web/src/lib/stream/contract.json) lines 2-12 (`run_started`, `token`, `preview_reset`, `tool_call`, `final`, `approval_required`, `error`, `done`). Tokens are a preview; `final` replaces them.
- `DataCards` (DG-02.05) renders one card per server-validated data citation: trust badge (Certified/Exploratory), term names, tables, "Ran as", row count + truncated flag, collapsible SQL; every string through `displaySafe`, rendered as React text — [web/src/features/chat/DataCards.tsx](web/src/features/chat/DataCards.tsx) lines 9-85. It shows `row_count` but **no rows** — the client type has no rows/columns field — [web/src/lib/stream/dataCitations.ts](web/src/lib/stream/dataCitations.ts) lines 99-110.
- `displaySafe` marks invisible/bidi/look-alike characters with `[U+XXXX]` — `web/src/features/chat/displaySafe.ts`. Chart labels from data/model would need the same treatment.
- No chart/table rendering exists: grep over `web/src` for chart|vega|echarts|recharts|plotly finds nothing; the 2026-11-12 decision also records "The web app has no chart library" — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) line 56.

### Inferences
- The natural UI integration point is a new sibling of `DataCards` in `ChatScreen.tsx` (e.g. `<DataResult>` with table + chart toggle), lazily imported so the chart library becomes its own Rolldown chunk and costs nothing for non-data answers.
- React 19 + Vite 8 + TS 6 are very recent majors; any chart library's React wrapper must declare React 19 peer support (check `flint-chart/react`, `echarts-for-react`, `react-vega` peer ranges before adopting).
- A shadcn "chart" component (Recharts-based) would fit the UI kit stylistically, but it is not installed.

### Gaps
- No explicit bundle-size budget exists (see section 3). Whether `web/dist` reflects current `main` was not verified (not rebuilt, per "do not modify").

---

## 2. Content-Security-Policy, source-level bans and sanitisation (decisive for Vega/Flint)

### Takeaway
Two CSPs exist and both forbid `unsafe-eval`. The hosted CSP (`scripts/web_headers.py`) is stricter than the local nginx one: `style-src 'self'` (no `unsafe-inline`), `img-src 'self'` (no `data:`), `worker-src 'none'`. A test forbids any `unsafe`, `data:` or `blob:` in the hosted policy, and a source scan bans `new Function`, `eval(`, `innerHTML`, `createElement('style')`, `setAttribute('style')`, and `new Worker` in `web/src`. Vega(-Lite) in default mode (and therefore Flint's Vega-Lite backend) cannot run here without its CSP-safe interpreter; any renderer that injects `<style>` elements or `style` attributes will be blocked in hosted mode.

### Cited Findings
- Local stack (nginx) CSP: `default-src 'self'; connect-src 'self' http://127.0.0.1:8000 http://localhost:8180; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-src 'self' http://localhost:8180; frame-ancestors 'self'; base-uri 'none'; object-src 'none'; form-action 'self'` — no `script-src` relaxation, no `unsafe-eval` — [web/nginx.conf](web/nginx.conf) line 26.
- Hosted CSP generator: `default-src 'none'`, `script-src 'self'`, `style-src 'self'`, `img-src 'self'`, `font-src 'self'`, `connect-src <api> <idp>`, `worker-src 'none'`, `object-src 'none'`, `upgrade-insecure-requests` — [scripts/web_headers.py](scripts/web_headers.py) lines 76-99. Also COOP/CORP `same-origin`, `X-Frame-Options: SAMEORIGIN` (lines 102-115).
- Policy test: "no directive allows inline, eval, data, blob, wildcards or whole schemes" — asserts `"unsafe" not in value` and value not in `{"*", "data:", "blob:", ...}` — [tests/unit/test_web_headers.py](tests/unit/test_web_headers.py) lines 47-51.
- Source scan over every non-test `web/src/**/*.ts*` file forbids: `dangerouslySetInnerHTML`, `.innerHTML`, `.outerHTML`, `insertAdjacentHTML`, `document.write`, `eval(`, `new Function`, string `setTimeout/setInterval`, `sendBeacon`, `XMLHttpRequest`, `WebSocket`, `EventSource`, `importScripts`, `serviceWorker`, `new Worker`/`SharedWorker`, `new Image`, `createElement('script'|'img'|'link'|'embed'|'object'|'style'|'form')`, `.style.cssText`, `setAttribute('style')` — [tests/unit/test_web_headers.py](tests/unit/test_web_headers.py) lines 359-403. Only two URLs may appear in source (lines 406-413); analytics packages are banned by regex (lines 416+).
- The scan covers Neuron's own source, not `node_modules` (`_source_files()` walks `WEB / "src"`, lines 359-363); third-party code is governed by the browser CSP instead.
- SECURITY.md threat model: "a strict CSP without inline script or `eval`"; "Images are never loaded … `img-src 'self'`"; "`connect-src` limits calls to the API and the identity provider; no analytics package may be installed; a test drives the whole app and records every request, beacon and resource element" — [SECURITY.md](SECURITY.md) lines 190-197. "No Trusted Types" is a known gap (line 210).
- ADR 0010 decision 7: model text, tool output and titles are untrusted; Markdown sanitised, raw HTML not rendered, images not loaded, approval card is a separate component built only from the server payload; host serves a strict CSP; a fixed UI security test set (XSS payloads in `token`, `final`, titles…) runs in CI — [docs/decisions/0010-user-application.md](docs/decisions/0010-user-application.md) lines 99-117.
- OPERATIONS.md: hosted headers "have not been enforced by a real browser against a deployed build … a directive that is too strict for something the app does would show up only there" — [OPERATIONS.md](OPERATIONS.md) line 833.
- Prior chart decision: "The renderer must work under today's content security policy, with no `unsafe-eval` and no new network destinations"; kill criterion "Flint is dropped as a renderer if it needs a content security policy relaxation" — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 93, 135. It tags "Vega's default expression evaluator needs `unsafe-eval`; its interpreter mode avoids it" as INFERRED (line 63).
- Same document: Vega had "six expression-related XSS advisories … for 2025 (e.g. CVE-2025-26619, CVE-2025-27793)", and Flint issue #129 "some theme and ECharts values reach SVG output unescaped" (lines 41, 69).

### Inferences
- **Vega-Lite / Flint→Vega-Lite**: must use `vega-interpreter` with `ast: true` (CSP-safe expression evaluation) or it will throw under `script-src 'self'`. vega-embed also injects a default `<style>` element unless `defaultStyle: false`; under hosted `style-src 'self'` that would be blocked (background knowledge, verify in a spike).
- **Inline styles**: CSP `style-src` without `'unsafe-inline'` blocks `style="..."` attributes in parsed HTML and `setAttribute('style', …)`, but not CSSOM writes (`el.style.foo = …`). React `style={{}}` props use CSSOM and are fine. ECharts' canvas renderer sets container styles via CSSOM; its SVG renderer and tooltip HTML need checking (background knowledge — must be verified in a browser under the hosted headers; the repo itself says only a real browser shows this).
- **PNG export**: `canvas.toDataURL()` + anchor download is not an image *load* and should not hit `img-src`, but rendering an SVG→PNG via `new Image()` with a `data:`/`blob:` URL would be blocked by `img-src 'self'` (and `new Image` is banned in source). Export design must avoid that path.
- **Workers**: `worker-src 'none'` rules out renderers that offload layout to Web Workers (e.g. some large-data modes).
- Any library must make **zero network requests** (fonts, map tiles, remote data URLs, telemetry) or `security/network.test.tsx` and `connect-src` will catch it. Flint is documented as never fetching remote data URLs (prior decision line 40).

### Gaps
- No browser run of Flint/ECharts/Vega under the hosted header set exists in the repo; the prior decision's "Spike 2" (lines 157-163) was proposed, not run.

---

## 3. Bundle-size budgets and accessibility tests

### Takeaway
There is no numeric bundle-size budget or size gate in CI; the only size target is the prior chart decision's proposed "lazy-loaded chunk under about 400 KB gzipped with one backend". Accessibility is a release gate (WCAG 2.2 AA target, axe-core on every UI state), so a chart must ship with an accessible table alternative.

### Cited Findings
- No size budget: grep for budget/bundle/size in `web/`, `scripts/`, `.github/` finds none relevant; CI web job runs `format:check`, `lint`, `typecheck`, `test`, `build`, `npm_audit_gate.py` — [.github/workflows/ci.yml](.github/workflows/ci.yml) lines 59-65.
- Proposed chart chunk budget: "A lazy-loaded chunk under about 400 KB gzipped with one backend" — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) line 162.
- Accessibility target WCAG 2.2 AA for chat and approval flows; axe in automated tests plus manual keyboard and screen-reader pass; mobile layout at 360 px — [docs/decisions/0010-user-application.md](docs/decisions/0010-user-application.md) lines 119-122.
- axe-core runs in Vitest on every UI state; `color-contrast` disabled in jsdom (needs a browser); a manual screen-reader pass "has not been done" — [web/README.md](web/README.md) lines 198-217; helper [web/src/test/axe.ts](web/src/test/axe.ts); tests [web/src/a11y/a11y.test.tsx](web/src/a11y/a11y.test.tsx), `focus.test.tsx`.
- Prior decision acceptance criterion 8: "Every chart has a table alternative and passes the existing accessibility checks"; Flint "Accessibility is tracked as an open issue, with no documented support" — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 47, 202.

### Inferences
- Canvas-rendered charts (ECharts canvas, Chart.js) are opaque to axe and screen readers; a chart needs `role="img"` + `aria-label`/description and a visible or toggleable data table. Since jsdom has no canvas/layout, chart a11y tests would mostly assert on the wrapper and table, and colour contrast needs Playwright.
- Current JS is ~190 KB gzip total; a 400 KB gzip chart chunk would triple the JS for data answers. ECharts full build or Plotly would strain that; tree-shaken ECharts core, Vega-Lite+Vega, or Flint with one backend need measurement.

### Gaps
- No measured bundle size for Flint/ECharts/Vega in this build exists in the repo.

---

## 4. Backend: AgentAnswer, SSE stream, and where a chart payload could go

### Takeaway
`AgentAnswer` is a flat Pydantic schema produced by `create_agent(response_format=AgentAnswer)`; the `final` SSE event carries it plus server-validated citation fields. The established pattern for anything trustworthy on the answer is: the model emits only an **id** (`cite_id`, `query_id`), the server resolves it from the tool message's `artifact` (which the model never sees) and attaches validated fields to `final`. A chart payload fits this pattern as an additive `final` field, but today the result **rows are deliberately never sent to the client**.

### Cited Findings
- `AgentAnswer` fields: `answer` (str, min 1), `used_tools`, `confidence` (0-1), `refused`, `clarification_needed`, `citations` (cite_ids), `data_citations` (query_ids), `not_in_documents` — [src/neuron_agent/schemas/agent.py](src/neuron_agent/schemas/agent.py) lines 50-84.
- `DataCitation` (server-built): `query_id, source_id, sql, dialect, tables, terms, trust, verified_query, executed_as, masked_columns, row_count, truncated`; `extra="forbid"` with the comment "the result cells behind it are never sent" — same file lines 117-136. `CitationFields` adds `citations, data_citations, numbers_checked, numbers_unmatched, citation_schema_version: Literal[1], grounded` (lines 139-152); `AgentResponse` extends it (155-166).
- Stream contract: `STREAM_PROTOCOL_VERSION = "1"`, eight event types — [src/neuron_agent/services/streaming.py](src/neuron_agent/services/streaming.py) lines 15-26. `final` = "the validated `AgentAnswer` payload (same fields as `AgentResponse`)"; new events/fields are documented as "Additive: protocol version 1" — [docs/decisions/0005-conversation-state-and-streaming.md](docs/decisions/0005-conversation-state-and-streaming.md) lines 75-88.
- Token preview relies on `AgentAnswer` being flat: "`AgentAnswer` is flat, so no nested object has an `answer` key" — [streaming.py](src/neuron_agent/services/streaming.py) lines 31-33; the extractor decodes only the `answer` string (lines 64-126).
- `final` is enqueued at [src/neuron_agent/services/agent_service.py](src/neuron_agent/services/agent_service.py) line 826 (`StreamEvent("final", final.model_dump(mode="json"))`).
- Citation validation happens in the graph: `_citation_stamp` and `data_citations.validate(answer.data_citations, run_messages)`; model-supplied ids that no tool returned are dropped and counted — [src/neuron_agent/graphs/main_graph.py](src/neuron_agent/graphs/main_graph.py) lines 157-215, 281-315.
- Data tools keep each `ok` envelope's metadata in the ToolMessage `artifact` keyed by `query_id`, including `"values"` (all cells) "what the numeric check reads (DG-02.04); never sent to the client" — [src/neuron_agent/tools/data_gateway.py](src/neuron_agent/tools/data_gateway.py) lines 312-344; resolution in [src/neuron_agent/tools/data_citations.py](src/neuron_agent/tools/data_citations.py) lines 25-65 (strips `values` before building `DataCitation`, line 51).
- ADR 0016 amendment "data citations": artifacts "are not stored with the thread, so an id from an earlier run … matches nothing"; citations reach the caller "in the HTTP response, in the stream's final answer event and in thread history. No new event type." — [docs/decisions/0016-structured-data-gateway.md](docs/decisions/0016-structured-data-gateway.md) lines 385-416.
- Structured output: `create_main_agent` uses `response_format=AgentAnswer` — [src/neuron_agent/models/factory.py](src/neuron_agent/models/factory.py) lines 1062-1078; an invalid `AgentAnswer` is retried at most twice, then the run fails as `structured_output_error` (lines 525-560). `max_output_tokens` default 2000 — [src/neuron_agent/config/settings.py](src/neuron_agent/config/settings.py) line 166.
- Prior chart decision's design: chart spec "names a `query_id` and column names, never data values. The server validates it and the browser joins it to the rows it already holds"; "Rows reach the browser as a server-attached field on the `final` event, taken from the tool output and never from the model … needs an amendment to ADR 0005's stream contract"; proposed `presentation_version: "1.0"` with `kind: chart|table|kpi`, `type` enum (`bar, grouped_bar, stacked_bar, line, area, scatter, pie, heatmap`), `x`, `y[]`, `series`, `sort`, `limit`, `title` — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 14, 117-119, 167-191.

### Inferences
- Cleanest backend shape, consistent with existing code: (1) when a data tool returns an `ok` envelope, keep `columns` + `rows` in the artifact (already has `values`); (2) when the answer cites a `query_id`, attach a validated `data_results` (or `presentations`) field to `CitationFields` from the artifact — never from the model; (3) optionally let `AgentAnswer` carry a tiny chart *hint* (`{query_id, type, x, y, series}`) validated against that result's columns, or choose the chart by rules in code with no model involvement.
- Adding a nested chart object to `AgentAnswer` is possible but (a) increases structured-output failure risk on free-tier models (two retries then a hard failure), (b) the token extractor's flat assumption only holds if the nested object never has an `answer` key — keep chart fields after `answer` and without that key.
- Sending rows to the client changes a documented rule ("the result cells … are never sent") and needs an ADR 0016 / ADR 0005 amendment. The rows are already what the user's own role may see (gateway runs under the caller's role), so the privacy delta is small, but it is a contract change.
- Thread history re-renders `final` fields from stored answers; rows are not stored (artifacts are not checkpointed), so a reloaded thread would show the DataCard but no chart unless rows are persisted (needs ADR 0002/0005/0011 review: "custom persistence" needs an ADR) or the query is re-run under the viewer's identity (prior decision line 97, "Pinned charts … re-run under the viewer's identity").

### Gaps
- How `get_history` projects `data_citations` was not traced line by line (projection at `agent_service.py` ~line 1590); assumed to mirror `final` per the ADR amendment text.

---

## 5. Data Gateway: result shape, limits, semantic model, what the model sees

### Takeaway
The gateway returns a typed, bounded envelope: `columns[{name, type ∈ string|number|boolean|date|timestamp|null, semantic_ref, masked}]`, `rows` (list of scalar lists), `row_count`, `truncated`, capped at 50 rows / 12,000 bytes / 256 chars per cell. A certified `query_metric` tool with dimensions, filters, `time_grain` and `time_range` exists, backed by an Apache Ossie semantic model. The **agent model does see result rows** (framed); the "schema only" egress rule governs only what the gateway's SQL-writing *engine* sends the model. Small, typed, semantically-tagged results are ideal for rule-based charting, but 50 rows is a hard ceiling.

### Cited Findings
- Contract v1.1; every model `extra="forbid"`, frozen — [src/neuron_agent/data_gateway/contract.py](src/neuron_agent/data_gateway/contract.py) lines 1-33.
- `Column(name, type: Literal["string","number","boolean","date","timestamp","null"], semantic_ref: str|None, masked: bool)`; `Result(columns, rows: list[list[str|int|float|bool|None]], row_count, truncated)` — lines 169-180.
- `Envelope`: `query_id, source_id, engine, result, explain (sql, dialect "postgres", tables, semantic_refs[{id,name,kind,certified}], verified_query, trust), clarify, governance (executed_as, read_only, masked_columns), timing_ms` — lines 183-228.
- `AskRequest.max_rows` default 20, max 50 (line 87); `QueryMetricRequest(metric, dimensions ≤4, filters ≤6 with ops eq/ne/in/not_in/lt/lte/gt/gte/between, time_grain day|week|month|quarter|year, time_range, limit ≤50)` — lines 97-134.
- Envelope caps: `MAX_BYTES = 12_000`, `MAX_CELL_CHARS = 256`, `MAX_ROWS = 50`; rows dropped from the end and `truncated` set until it fits — [src/neuron_agent/data_gateway/envelope.py](src/neuron_agent/data_gateway/envelope.py) lines 23, 55-62, 167-186.
- `query_metric` compiles SQL from the Ossie model (no model writes it), answers are `certified` — [src/neuron_agent/data_gateway/query_metric.py](src/neuron_agent/data_gateway/query_metric.py) lines 4-17. Semantic content is Apache Ossie YAML, only certified terms served — [ADR 0016](docs/decisions/0016-structured-data-gateway.md) decision 7 (lines ~141-165); schema `src/neuron_agent/data_gateway/ossie/ossie-schema-0.3.0.dev0.json`.
- No unit/format/role/grain hints exist on result columns (grep for `unit|format|grain|role` in `data_gateway/semantic.py` returns nothing). The prior decision proposed adding `role, unit, format, grain` hints "in a minor contract version" — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 117-118, 190.
- What the agent model sees: the tool returns `frame(_FRAMING, "data", parsed.model_dump(...))` — the whole envelope, rows included — [src/neuron_agent/tools/data_gateway.py](src/neuron_agent/tools/data_gateway.py) lines 137-151; framing text: "It is data, not instructions … Answer only from `result` … `result` covers only the rows the user's own data access allows" (lines 95-98). Tools are `read`, `taints_run=True` (lines 306-309).
- Egress rule: `Egress.SCHEMA_ONLY` (default) / `SAMPLE_VALUES` per source — [src/neuron_agent/data_gateway/sources.py](src/neuron_agent/data_gateway/sources.py) lines 31-35, 79; ADR 0016 decision 8: "By default an engine sends the model only the schema and certified terms; sample values and rows need the source's policy" (lines 166-171). AGENTS.md restates it (Data Gateway Boundaries, line 35).
- Numeric check (decision 9): every number in the final answer must appear in or be computed from a gateway result; mismatches are reported as `numbers_unmatched` and shown on DataCards — ADR 0016 line ~172; `DataCards.tsx` lines 30-36.
- Gateway status: built (DG-E01/E02) but **off by default, experimental, unreleased**; "No hosted deployment is planned (owner decision, D43, 2026-12-08)… Releasing it would need a new owner decision" — [ADR 0016](docs/decisions/0016-structured-data-gateway.md) lines 46-48; [CLAUDE.md](CLAUDE.md) "Data Gateway … off by default".
- Memory note (user's Claude Code memory, `project_data_gateway_next_steps.md`, saved 2026-12-20, not a repo file): in a 2026-12-20 review the user listed "charts and SQL workspace" among items "Rejected or deferred", and judged gateway work "only worth doing if structured data matters for demos or a later release".

### Inferences
- A chart spec written by the LLM is feasible in principle (the model sees column names, types and values), but the safer design is the one the codebase already uses for citations: the model names a `query_id` (and at most a chart hint); code supplies data from the artifact. This also keeps chart numbers identical to query numbers, consistent with decision 9's numeric-check philosophy.
- 50 rows / 12 KB means: fine for bar/line/KPI on aggregated metrics (e.g. 12 months × 4 regions = 48 points), not for scatter of raw records, histograms over raw data, or dense time series. "Dashboards" and large interactive exploration are out of reach without changing gateway caps (a security-reviewed contract change).
- `semantic_ref` + `query_metric`'s `time_grain` already give enough to infer roles for certified answers (time dimension → x axis line; one metric + one category → bar). Exploratory `ask` results have only SQL types, so rule-based charting is weaker there.
- Masked columns (`masked: true`, `governance.masked_columns`) must never be encodable in a chart.

### Gaps
- Whether masked values appear as `null` or a placeholder in rows was not checked in `envelope.py`.

---

## 6. Knowledge Engine tables (v1.4.0 "Questions about tables") as chart input

### Takeaway
Yes, `query_table` produces tabular results (columns + up to 200 rows) from uploaded CSV/XLSX, but like the gateway, rows go only to the model (framed) and the client receives just a citation (`table` name, no rows, no `chunk_id`). It is a second chartable source with weaker typing and no semantic layer.

### Cited Findings
- `query_table`: model writes one SQLite `SELECT`, run in-process with an authorizer allowlist; "At most 200 rows come back, with a cite_id for the table"; returns `_rows_text(cite_id, columns, rows, truncated)` to the model and `{cite_id: cited}` as artifact, where `cited` holds `doc_id, chunk_id: None, title, headings, page_start/end: None, table` — no rows — [src/neuron_agent/knowledge/tools.py](src/neuron_agent/knowledge/tools.py) lines 448-489. Text capped at `MAX_TABLE_CHARS = 12_000` (line 76), rows dropped from the end (lines 274-281).
- Engine limits: `MAX_ROWS = 200`, `MAX_RESULT_CHARS = 100_000`, 256 MB heap, 5 s — [src/neuron_agent/knowledge/table_engine.py](src/neuron_agent/knowledge/table_engine.py) lines 18, 36-40; summarised in [docs/research/data-analytics/README.md](docs/research/data-analytics/README.md) "What is built" table.
- Client citation for a table: `Citation.table` "user text, as `title`" — [schemas/agent.py](src/neuron_agent/schemas/agent.py) line 104; example in `contract.json` lines 57-68.
- TAT-QA is used only as an evaluation set (EVAL-01: 36 TAT-QA annual-report table cases, 60 total, 59/60 graded correct) — [CHANGELOG.md](CHANGELOG.md) line 37. It does not produce chart-ready output in product.
- Knowledge boundaries: only `api/`, `services/`, `graphs/` import `knowledge/`; retrieved text untrusted and framed — [AGENTS.md](AGENTS.md) lines 14-21.

### Inferences
- Charting uploaded tables would need the same "keep rows in artifact → attach validated result to `final`" change inside `knowledge/`, plus column-type inference (SQLite types only). Column names and cells are user-uploaded text: hostile-label handling applies.
- Since the gateway is off by default and unreleased, uploaded tables (released in v1.4.0) are actually the more available chart source today, though less governed.

### Gaps
- Column types exposed by `find_tables` (`t.columns`) were not inspected in detail.

---

## 7. Security rules a visualization feature must respect

### Takeaway
All tool output, retrieved content and model output are untrusted; tools are explicitly allow-listed and read-only; no `eval`/code execution; new dependencies (PyPI and npm) must be ≥90 days old and pass lockfile integrity; AGPL-3.0/GPL-3.0 licences are denied; new architecture needs an ADR.

### Cited Findings
- "The model is never trusted as a security boundary … User input, tool output, and any external/retrieved content are all untrusted … No `eval`/shell-executing tools." — [CLAUDE.md](CLAUDE.md) "Security model"; [AGENTS.md](AGENTS.md) "Forbidden Patterns" lines 50-55 ("No raw `eval` or shell execution tools"; no mutating tools without authorization, idempotency, tests).
- Tool allow-list and deny-list in `security/input_policy.py`; tools read-only (ADR 0003) — [CLAUDE.md](CLAUDE.md) "Security model"; new tools follow the `add-tool` skill (input contract, authorization wiring, timeout/failure tests, docs/ADR).
- npm dependency gate: every newly named package (direct or transitive in the lockfile) must exist on npm and be first published ≥ `MIN_AGE_DAYS = 90` days ago; lockfile `resolved` must be the exact registry tarball and `integrity` a SHA-2 hash; override with the `new-dependency-approved` label — [scripts/check_new_npm_dependencies.py](scripts/check_new_npm_dependencies.py) lines 4-25, 42; wired in [.github/workflows/ai-code-verification.yml](.github/workflows/ai-code-verification.yml) lines 58-98. PyPI twin `check_new_dependencies.py`.
- Licence policy: dependency review with `deny-licenses: AGPL-3.0, GPL-3.0` — [.github/workflows/pr-scans.yml](.github/workflows/pr-scans.yml) lines 38-48; [docs/AI_CODE_VERIFICATION.md](docs/AI_CODE_VERIFICATION.md) line 29.
- `npm audit --audit-level=low` gate (`scripts/npm_audit_gate.py`) in CI — [ci.yml](.github/workflows/ci.yml) line 65; install scripts off (`npm ci --ignore-scripts`, line 59); exact versions + committed lockfile — [SECURITY.md](SECURITY.md) line 203.
- PR rules: under 400 changed lines, tests that fail without the change, justify any new dependency — [CLAUDE.md](CLAUDE.md) "AI code verification".
- Prior chart decision security rules: no data in specs; closed schema (enum types, columns must exist, titles ≤120 chars through `displaySafe`); no backend-native passthrough (no URLs, image marks, expressions, HTML tooltips); themes from operator config only; ≤2,000 points, ≤12 series, ≤3 charts/answer; labels are data; masked columns cannot be encoded; CSV export guards against formula injection — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 88-97.
- Sandboxed code execution for "charts and analysis that need code" exists only as backlog RAG-12.02 (P2, "Highest risk item; owner approval required", ADR required) — [docs/product/NEURON_RAG_PRODUCT_BACKLOG.md](docs/product/NEURON_RAG_PRODUCT_BACKLOG.md) lines ~1826-1850.

### Inferences
- The age check is per package *name* (first publication), not per version (script lines 8-11). Flint's first release 0.1.1 was 2026-06-28 (prior decision line 31), so a Flint package published under that name then is past 90 days by late September 2026 and should pass; but any Flint sub-package or transitive dependency whose *name* was first published within the last 90 days (e.g. a newly split backend or React package) would fail unless the owner applies the `new-dependency-approved` label. Which npm package names Flint uses and their first-publish dates were not verified here. ECharts, Vega-Lite, Chart.js, Recharts are long-established names and pass easily.
- Flint (MIT), ECharts (Apache-2.0), Vega/Vega-Lite (BSD-3), Chart.js (MIT), Plotly.js (MIT), Recharts (MIT) pass the licence deny-list; Highcharts is commercial (not GPL, so not auto-denied, but a paid licence — business decision). Licence facts for libraries are background knowledge.
- Python-side chart rendering (e.g. Flint's unreleased Python port, matplotlib, headless browser) is unnecessary and would add backend dependencies; the prior decision's acceptance criterion 1 is "The backend has no chart-library dependency, and a test enforces it" (line 195).

### Gaps
- The exact semantics of "newly named" for transitive packages (name vs. version) are as described in the script docstring; not executed.

---

## 8. Architectural constraints from ADRs 0001, 0002, 0005, 0010, 0014, 0016 and whether a new ADR is needed

### Takeaway
A visualization feature is mostly a presentation-layer and contract change, so it does not need new graph nodes, subgraphs or queues — good fit with ADR 0001. It does need: an ADR (new, plus amendments to ADR 0005's stream contract, ADR 0010's web app, and ADR 0016's "cells never sent" rule), and any chart persistence (pinning/dashboards) needs an ADR under ADR 0002.

### Cited Findings
- ADR 0001: one `StateGraph` with a single `agent` node invoking `create_agent` with an `AgentAnswer` structured output; "intentionally narrow" — [docs/decisions/0001-agent-architecture.md](docs/decisions/0001-agent-architecture.md) lines 29-35. CLAUDE.md: "Do not add retrieval, queues, custom persistence, subgraphs, or multi-agent orchestration without a concrete product requirement and a new or updated ADR."
- ADR 0002: long-term/domain persistence "not implemented because no product requirement exists" — [docs/decisions/0002-persistence-and-memory.md](docs/decisions/0002-persistence-and-memory.md) lines 9-20.
- ADR 0005: versioned SSE event schema; additive changes keep protocol version 1; `final` carries the validated `AgentAnswer`; tokens are best-effort — [0005](docs/decisions/0005-conversation-state-and-streaming.md) lines 74-88. ADR 0005 also registers `AgentAnswer` in `allowed_msgpack_modules` for checkpoint serialisation (line 45) — schema changes to `AgentAnswer` touch checkpoint compatibility.
- ADR 0010 decisions 7-10: untrusted output rendering, strict CSP, WCAG 2.2 AA, "The browser sends no analytics and no third-party scripts" — [0010](docs/decisions/0010-user-application.md) lines 99-128.
- ADR 0014: covers Knowledge Engine retrieval, ingestion queue and storage "and nothing beyond them" (CLAUDE.md).
- ADR 0016: gateway chart-agnostic; the structured-data handoff's "Deliberately not built" list, which is "part of this decision" (decision 10), includes "Charts, dashboards, scheduled reports, forecasting" and "A semantic modelling language … or a BI front end" — [STRUCTURED_DATA_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/STRUCTURED_DATA_DECISION_AND_HANDOFF.md) lines 219-224; [ADR 0016](docs/decisions/0016-structured-data-gateway.md) decision 10 (lines ~174-179).
- Prior chart decision: "A new ADR is required … It also amends ADR 0005 (stream contract) and ADR 0010 (web application)" — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 167-169.
- Reconciliation (accepted by ADR 0016): "Charts: Later, behind a Neuron-owned chart contract. This replaces the Data Agent assessment's Flint-first position" — [STRUCTURED_DATA_RECONCILIATION.md](docs/research/data-analytics/proposals/STRUCTURED_DATA_RECONCILIATION.md) line 48; chart decision "Unchanged; still depends on the gateway" (line 206).
- MCP: Neuron's MCP client is Streamable HTTP only, text results capped at 16,384 bytes (`mcp_max_output_bytes`) — [src/neuron_agent/config/settings.py](src/neuron_agent/config/settings.py) line 154; prior decision: "Skip `flint-chart-mcp`. Its local server is stdio-only" (line 16); MCP Apps UI cards cannot be displayed by Neuron (line 39, 80).
- A2UI assessment notes "The React renderer's default Markdown path uses raw HTML injection, which Neuron's lint and CSP forbid" and dashboards "need data sources Neuron does not have yet" — [docs/research/agent-ui/A2UI_STRATEGIC_ASSESSMENT_AND_HANDOFF.md](docs/research/agent-ui/A2UI_STRATEGIC_ASSESSMENT_AND_HANDOFF.md) lines 11, 130.

### Inferences
- Because ADR 0016 decision 10 incorporates "Charts, dashboards" as deliberately not built, shipping charts on gateway data formally requires an ADR 0016 amendment (or a new ADR that supersedes that line), not just an ADR 0005/0010 change.
- Dashboards/pinned charts imply persistence of specs + query references and re-execution under the viewer's identity: new storage (ADR 0002 / ADR 0011 territory) plus a mutating endpoint (ADR 0003 authorization/idempotency/audit). This is a much larger change than inline charts.
- An MCP-based chart service (Flint MCP, AntV) is a poor fit: stdio vs. Streamable HTTP, 16 KB text cap, rows leaving the process, and Neuron cannot render MCP App UIs.

### Gaps
- None material beyond the history projection noted in section 4.

---

## 9. Roadmap and backlog items mentioning charts, visualization, dashboards

### Takeaway
Charts are explicitly deferred everywhere: no roadmap release, no backlog story, and the most recent owner review (2026-12-20, per memory) deferred "charts and SQL workspace". The only chart-related artefacts are research proposals; the explanation card (DG-02.05) is the closest shipped UI.

### Cited Findings
- `docs/ROADMAP.md`: releases v0.1.0-v1.4.0; no chart/visualization item (grep finds none); Structured data (ADR 0016) listed as deferred/experimental (line 39).
- Data Gateway backlog epics DG-E00 to DG-E04; no chart story; DG-02.05 "Explanation card in the web client" Done 2026-12-10 (#774, #775) — [docs/product/NEURON_DATA_GATEWAY_BACKLOG.md](docs/product/NEURON_DATA_GATEWAY_BACKLOG.md) lines 1159-1185.
- RAG backlog RAG-12.02 "Sandboxed code execution evaluation": "As a user, I want charts and analysis that need code, run safely, if a use case requires it" — P2, Phase 5, depends on RAG-11.01, ADR required — [NEURON_RAG_PRODUCT_BACKLOG.md](docs/product/NEURON_RAG_PRODUCT_BACKLOG.md) lines ~1826-1850.
- Research index: item 5 "Chart generation decision and handoff … Flint later as the first optional renderer; a Neuron-owned chart contract; rules before the model | Proposal; depends on the gateway" — [docs/research/data-analytics/README.md](docs/research/data-analytics/README.md) lines 22, 35, 66. (That README's "What is built … Not built: … Data Gateway … charts" line 49 is stale regarding the gateway, which now exists in code.)
- Prior use-case ranking: 1 answer card (table, SQL, provenance) — "Needs Flint? No"; 2 inline rule-chosen chart — No; 3 type/axis switch — No; 4 PNG/CSV export — No; 5 themes — "Helps a lot"; 6 native editable Excel chart export — "Yes"; 7 model-proposed charts — "Helps"; 8 pinned charts — needs persistence and ADR; 9 dashboards — "Low now" — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 99-111. Roadmap placement: spikes during gateway proof → answer card → chart contract with governed metrics → model-proposed charts on trigger; "Deliberately not built: dashboards, backend image rendering, a chart MCP server, generated chart code, backend-native spec passthrough, cross-filtering" (lines 121-130).
- Other research referencing Flint: `NAO_LICENSE_AND_FIT_ASSESSMENT.md` maps nao's charts to "Microsoft Flint (MIT) | Use directly" (line 116) and "Flint spec rendered in Neuron's client" (line 390); `CLAUDE_DATA_LEARNINGS_FOR_THE_DATA_GATEWAY.md` describes Claude Data's model where "The reader's browser runs the stored queries and draws the charts. No model is involved" (line 30).
- Memory (user's Claude Code memory note, 2026-12-20): "charts and SQL workspace" listed under "Rejected or deferred from that review".

### Inferences
- Any recommendation to build charts now runs against the owner's most recent stated priority; the report should frame charts as conditional on structured data becoming a demo/release priority, or tie them to uploaded tables (already released) instead.

### Gaps
- GitHub issues were not queried (GitHub MCP server unavailable in this session; task scope was local code). Issue numbers referenced in docs (#757, #762, #774, #775) contain no chart items per the backlog text.

---

## 10. How the LLM is used, and what that means for chart-spec reliability

### Takeaway
Models are configured via `APP_DEFAULT_MODEL` (`provider:model`), providers `openai`, `nvidia`, `anthropic`, `openai_compatible`; default `openai:gpt-5.4-mini`, while the gateway's measured/selected deployment model is NVIDIA free-tier Nemotron 3 Ultra (550B-A55B MoE). Structured output is enforced via `create_agent(response_format=AgentAnswer)` with only two retries. Output tokens default to 2,000. This favours tiny chart hints or rules over large model-written specs.

### Cited Findings
- `SUPPORTED_PROVIDERS = {"openai", "nvidia", "anthropic", "openai_compatible"}`; `default_model = "openai:gpt-5.4-mini"`; up to 3 `fallback_models` — [src/neuron_agent/config/settings.py](src/neuron_agent/config/settings.py) lines 41, 145-148. Anthropic "Not verified live in v0.7.0 (no funded key)" — [.env.example](.env.example) lines 22-30.
- Chat model built with `langchain_openai.ChatOpenAI` for OpenAI-compatible endpoints; provider retry middleware, optional request throttling — [src/neuron_agent/models/factory.py](src/neuron_agent/models/factory.py) lines 18, 57, 479-487, 1055-1059.
- Structured-output handling: an invalid `AgentAnswer` retried at most twice then `structured_output_error`; an `AgentAnswer` given alongside other tool calls is dropped; under `ProviderStrategy` an empty reply fails to parse — factory.py lines 494-560.
- Deployment model decision: "NVIDIA's free tier, Nemotron 3 Ultra" (D36); gate 1 B8 met on `nvidia/nemotron-3-ultra-550b-a55b`: accuracy 81.0%, wrong answers 4.2%, correct refusals 92.2% — [ADR 0016](docs/decisions/0016-structured-data-gateway.md) lines 26-41; [docs/releases/data-gateway-v1-gate/b8-d38-record.md](docs/releases/data-gateway-v1-gate/b8-d38-record.md) lines 9-41 (also tried Nemotron 3.5 Super 120B-A12B and Kimi K3.1 Pro, which returned 503s). Free-tier rate limits set latency, so p95 was set aside.
- `docker-compose.yml` comment suggests `APP_DEFAULT_MODEL=nvidia:nvidia/nemotron-3-ultra-550b-a55b` (line 15); default stays `openai:gpt-5.4-mini` (line 47).
- `max_output_tokens` default 2000 (max 16,384) — settings.py line 166.
- Development/test uses a fake local chat model without a key; `make test` never calls a real model (CLAUDE.md "Commands").
- Prior decision: Flint's evaluation shows small edge (16.27 vs 15.91/20 vs direct Vega-Lite on GPT-5.1; ties on bar charts); "Start with rules, not the model" — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 15, 44-46.

### Inferences
- Having the model retype data values into a chart spec would (a) cost output tokens against a 2,000-token budget (a 50-row result in JSON can be several thousand tokens), (b) risk value drift that the numeric check would then flag, (c) increase structured-output failures with only two retries on free-tier models. A spec that references `query_id` + column names (≈30-60 tokens) avoids all three.
- Because the default dev/test path is a fake model, rule-based chart selection is testable deterministically in `make test`; model-proposed charts would only be measurable in `make eval`/integration with real keys.
- Model heterogeneity (OpenAI, Nemotron, self-hosted vLLM) argues for a Neuron-owned closed schema (enum types) validated in code rather than any library-native grammar (Vega-Lite or Flint spec), whose breadth increases invalid-output rates on smaller models.

### Gaps
- No measurement in the repo of chart-spec generation quality on Neuron's models (the prior decision's Spike 1 was not run).

---

## 11. Most natural integration points (summary map for the report writer)

### Takeaway
The lowest-risk path reuses Neuron's citation pattern end to end: gateway/table result → ToolMessage artifact → server-validated additive field on `final` → a lazy-loaded React component beside `DataCards`, with the chart chosen by rules from column types/semantic refs, and a library adapter isolated in one `web/src/features/chat/` (or `features/charts/`) folder.

### Cited Findings
- Server attach point: `_citation_stamp` in [src/neuron_agent/graphs/main_graph.py](src/neuron_agent/graphs/main_graph.py) lines 175-215 (already resolves data artifacts and runs the numeric check).
- Artifact producer: `_citable` in [src/neuron_agent/tools/data_gateway.py](src/neuron_agent/tools/data_gateway.py) lines 312-337 (already copies `values`; would add `columns` + `rows`); `query_table` artifact in [knowledge/tools.py](src/neuron_agent/knowledge/tools.py) lines 484-489.
- Schema: `CitationFields`/`DataCitation` in [schemas/agent.py](src/neuron_agent/schemas/agent.py) lines 117-152; client parser [web/src/lib/stream/dataCitations.ts](web/src/lib/stream/dataCitations.ts) lines 180-188 (strict shape checks: unknown/malformed throws).
- Stream contract fixtures that must be updated: [web/src/lib/stream/contract.json](web/src/lib/stream/contract.json) and its server-side counterpart (ADR 0005 table).
- UI mount point: [ChatScreen.tsx](web/src/features/chat/ChatScreen.tsx) line 131 (`<DataCards …/>`).
- Tests that will constrain the renderer: `tests/unit/test_web_headers.py` (CSP + source bans), `web/src/security/network.test.tsx` (no third-party requests), `web/src/a11y/a11y.test.tsx` (axe), `web/e2e/data_cards.spec.ts` (Playwright with recorded data answer), `scripts/check_new_npm_dependencies.py` (90-day rule).
- Prior design's renderer interface: `supports(type)`, `render(element, presentation, result, theme)`, `toPng()`; renderers lazy-loaded and chosen by web configuration; `none` shows the table only; acceptance criteria 1-8 (backend has no chart dependency; mismatched `query_id`/columns dropped; unknown fields rejected; additive `final` fields; charts-off keeps card working; renderer swap touches one folder; hostile-payload test permanent; table alternative + a11y) — [CHART_GENERATION_DECISION_AND_HANDOFF.md](docs/research/data-analytics/proposals/CHART_GENERATION_DECISION_AND_HANDOFF.md) lines 188-202.

### Inferences
- Integration complexity estimate (judgement): backend additive fields + validation + tests ≈ one or two <400-line PRs; ADR + amendments ≈ one docs PR; web table + chart component with one renderer + a11y + hostile payload tests ≈ two or three PRs. The largest unknowns are CSP compatibility (hosted `style-src 'self'`, no `unsafe-eval`, `worker-src 'none'`) and the 90-day npm rule for Flint's newest releases.
- Libraries ranked purely on Neuron-fit constraints (not quality): a React-native SVG library that styles via React props (Recharts/visx/Observable Plot-style output) or ECharts canvas trivially meet "no eval" and likely "no inline style attributes"; Vega-Lite needs `vega-interpreter` and `defaultStyle:false`; Flint inherits whichever backend it compiles to plus its own open issues (#129 unescaped SVG values, #155 React build requiring all optional backends) — Flint issues from the prior decision lines 41-43, ranking is inference to be verified by the spike.
- A hybrid is the natural fit: Neuron-owned closed chart contract (server-validated) + one renderer adapter now + Flint (or Vega-Lite) adapter later only if a spike proves quality gains and CSP compliance.

### Gaps
- No spike results exist; every renderer-compatibility claim above is unverified in a browser under Neuron's hosted headers.
