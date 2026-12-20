# Own the chart contract, not Flint

**Microsoft Flint is not genuinely better for Neuron today.** Neuron should not adopt it now, either as its chart format or as its first renderer. The right design is a hybrid: Neuron owns a small chart contract, picks charts by rules in code, and renders them through one hand-mapped Vega-Lite runtime. Flint stays an optional compiler that can slot into that same runtime later, if model-proposed charts are ever needed. Flint is a real, MIT-licensed Microsoft Research compiler with broad features: about 51 chart types, 45 semantic types, 14 themes and 23 interaction presets in code ([GitHub](https://github.com/microsoft/flint-chart)). But its only quality evidence is the authors' own LLM-judged study. That study shows a gain of about 0.4 to 0.6 points out of 20 over directly written Vega-Lite, and ties on simple bar charts ([MSR blog](https://www.microsoft.com/en-us/research/blog/flint-a-visualization-language-for-the-ai-era/)). Simple charts are exactly what Neuron's 50-row, 12 KB Data Gateway results can hold. Flint's strongest features are idle at that scale: overflow layout, faceting up to 36 panels, and a 100,000-row validator. Its weakest points meet Neuron's hardest constraints: a hosted CSP with `style-src 'self'` and no `unsafe-eval`, a rule that result cells are never sent to the browser, ADR 0016 decision 10 listing charts as "deliberately not built", and an open Flint escaping issue (#129) that by itself trips the kill criterion in the 2026-11-12 proposal. **The 2026-11-12 proposal's architecture is confirmed, its Flint verdict is amended, and its timing is overturned.** On 2026-12-20 the owner deferred "charts and SQL workspace". So the decision is **NO-GO for building charts this cycle, NO-GO for Flint as a committed dependency, and a conditional GO for the hybrid architecture once a named trigger fires.**

## Flint compiles semantics into other libraries' specs; it draws nothing itself

### The intermediate language and three-stage compiler

Flint is a TypeScript compiler. Its input is a JSON intermediate language, `ChartAssemblyInput`, with five parts: `data` (`{values}` or a local `{url}`), per-field `semantic_types`, a library-agnostic `chart_spec` (chart type plus encodings), an optional `theme_spec` and an optional `interaction_spec` ([types.ts](https://github.com/microsoft/flint-chart/blob/main/packages/flint-js/src/core/types.ts)). The LLM-facing idea is that the model writes about 10 lines: a chart type, field names and a semantic type per field. A deterministic compiler then derives the axis zero baseline, number formats, colour schemes, sizing and legend placement ([flint-js README](https://github.com/microsoft/flint-chart/blob/main/packages/flint-js/src/README.md)).

The pipeline has three stages ([architecture.md](https://github.com/microsoft/flint-chart/blob/main/docs/architecture.md)):

- **Semantic frontend.** It resolves channel semantics, the zero decision and temporal conversion into a backend-neutral IR, `ChannelSemantics`. Semantic types are tiered, so a coarse label degrades gracefully, and an unknown type falls back to a generic `Value` ([arXiv](https://arxiv.org/html/2607.20775v1)).
- **Layout optimizer.** It assigns channel budgets: an "elastic budget" for discrete axes, a "gas-pressure stretch" for continuous ones, and an aspect-ratio guard.
- **Per-backend code generator.** It emits a native spec plus `_warnings`.

"Named views" are also computed in the compiler, not by the LLM: transpose, permute and chart-type transitions. A host stores only a pivot state id.

```mermaid
flowchart LR
  subgraph IL["Flint IL: ChartAssemblyInput"]
    D[data.values]
    S[semantic_types]
    C[chart_spec: chartType + encodings]
    T[theme_spec]
    I[interaction_spec]
  end
  IL --> F1["Stage 1 frontend<br/>resolveChannelSemantics, zero decision,<br/>temporal conversion → ChannelSemantics IR"]
  F1 --> F2["Stage 2 optimizer<br/>channel budgets, filterOverflow,<br/>computeLayout, facet/radial models"]
  F2 --> F3["Stage 3 codegen<br/>build*Encodings, template.instantiate,<br/>applyLayoutToSpec + _warnings"]
  F3 --> VL[Vega-Lite spec<br/>39 types, themes, interactions, a11y]
  F3 --> EC[ECharts option<br/>37 templates, theming incomplete #132]
  F3 --> CJ[Chart.js config<br/>22 templates, no SVG]
  F3 --> PL[Plotly figure<br/>38 templates]
  F3 --> XL[Excel chart artifact]
  VL --> R1[vega + vega-lite runtime]
  EC --> R2[echarts runtime]
  CJ --> R3[chart.js runtime]
  PL --> R4[plotly.js runtime]
```

### Size, packaging and dependencies

The implementation is substantial. It has about 153k lines of TypeScript and about 2,817 test cases in 188 files, ships ESM and CJS builds with `.d.ts` for every subpath, and offers a `flint-chart/react` component with React ≥18 as an optional peer ([repo](https://github.com/microsoft/flint-chart)). Version 1.2.2 (2026-12-16) lists all four rendering libraries as hard runtime dependencies, not optional peers: `vega ^6.2`, `vega-lite ^5 || ^6`, `echarts ^6.1`, `chart.js ^4` and `plotly.js-dist-min ^2.35`, plus `@floating-ui/dom`, `vega-tooltip` and d3 modules. The npm tarball unpacks to **68.6 MB in 658 files** ([npm](https://www.npmjs.com/package/flint-chart)). Subpath exports and `"sideEffects": false` should let a bundler keep a single backend, but nobody has measured that, and the repo publishes no size budget. The companion `flint-chart-mcp` package adds the MCP SDK, `@napi-rs/canvas` and `@resvg/resvg-js` for server-side PNG and SVG rendering ([npm](https://www.npmjs.com/package/flint-chart-mcp)). The Python port (`flint-py` 0.1.0, Vega-Lite only) is unreleased, and PyPI returned 404 on 2026-12-20 ([README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md)). Any Flint compile therefore runs in the browser or in a Node process, never in Neuron's Python backend.

One design property matters more than the others: **Flint's output is a standard Vega-Lite or ECharts spec.** A host can use Flint purely as a compiler in front of a mainstream renderer, then freeze, fork or remove it without changing how charts are drawn. That is what makes the hybrid recommended below cheap.

### The problem Flint claims to solve, and how much evidence backs it

The blog frames the problem as a trap ([MSR blog](https://www.microsoft.com/en-us/research/blog/flint-a-visualization-language-for-the-ai-era/)). Short specs that rely on defaults "often produce uninspiring charts". Polished specs are long and brittle. LLMs make errors in low-level details. Flint's answer is to make the LLM output small and let a compiler own the details. It also claims that when a user swaps fields or chart types, "the compiler re-derives all parameters automatically — no LLM call needed."

The paper's §5.2 evaluation compared a Flint agent with direct Vega-Lite ("DirectVL") on 315 questions over 63 TidyTuesday tables. A GPT-5.1 vision grader scored each chart out of 20 ([arXiv](https://arxiv.org/html/2607.20775v1)):

| Generator model | Flint wins / ties / DirectVL wins | p | Mean score, Flint vs DirectVL |
|---|---|---|---|
| GPT-5.1 | 129 / 65 / 118 | 0.05 | 16.27 vs 15.91 |
| GPT-5-mini | 140 / 65 / 106 | 0.001 | 16.16 vs 15.60 |
| GPT-4.1 | 135 / 70 / 106 | 0.004 | 15.91 vs 15.34 |

The gain is real but small, and it **grows as the generating model gets weaker**. DirectVL ties or wins on simple charts such as single-series bars. The rows sum to 311 or 312, not 315, and the paper does not explain the gap. The study reports no human ratings, no invalid-spec rates, no token counts and no independent replication. The "85% shorter than native code" figure comes from a hand-written case study on synthetic data. The defensible benefits are engineering properties, not measured outcomes: shorter model output, deterministic re-layout when a field or chart type changes, and consistent theming. One detail cuts in Neuron's favour when weighing relevance: the study's median aggregated chart had **37 rows** ([arXiv](https://arxiv.org/html/2607.20775)). That is close to Neuron's 50-row cap, so the small measured edge is the edge Neuron should expect, not an underestimate.

### What is proven in code and what is not

| Capability | Status in 1.2.2 | Evidence | Caveat for Neuron |
|---|---|---|---|
| ~51 chart types (README says 52) | **Proven in code** | Template grep: Vega-Lite 39, ECharts 37, Plotly 38, Chart.js 22 ([repo](https://github.com/microsoft/flint-chart/tree/main/packages/flint-js/src)) | 12 types (Sankey, Treemap, Funnel, Gauge…) exist only on non-Vega backends |
| 45 semantic types + registry | **Proven in code** | `core/semantic-types.ts`, `type-registry.ts` | One field maps to one type; the paper names this as a limitation |
| Automatic layout, overflow warnings, 36-panel facet cap | **Proven in code** | `compute-layout.ts`, `filter-overflow.ts`; [CHANGELOG](https://raw.githubusercontent.com/microsoft/flint-chart/main/CHANGELOG.md) | Mostly idle at ≤50 rows |
| 14 theme presets, extensible | **Proven** for Vega-Lite and Plotly | `core/theme/presets/`; [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md) | ECharts theming incomplete ([#132](https://github.com/microsoft/flint-chart/issues/132)) |
| 23 interaction presets → semantic events | **Proven for Vega-Lite**; other backends unclear | `src/interactive/presets/`; [roadmap doc](https://github.com/microsoft/flint-chart/blob/main/docs/interaction-capability-roadmap.md) | The design doc says other backends have "no interaction runtime yet"; breaking change in patch 1.2.2 |
| Keyboard and screen-reader navigation | **Proven, opt-in, Vega-Lite only** | [design-accessible-navigation.md](https://github.com/microsoft/flint-chart/blob/main/docs/design-accessible-navigation.md) | Not on by default; issue [#48](https://github.com/microsoft/flint-chart/issues/48) open; no WCAG statement |
| Boards (dashboards) | **Implemented in the MCP layer only** | `flint-mcp/src/board.ts`, `validate_board` | Needs an MCP Apps host; Neuron cannot display those |
| SVG/PNG/Excel export | **Proven** (`renderSvg`, MCP `render_chart`, `assembleExcel`) | `render/index.ts`; [render-performance.md](https://github.com/microsoft/flint-chart/blob/main/docs/render-performance.md) | Chart.js has no SVG path; server PNG needs Node |
| Maps and choropleths | **Proven** (1.1, 2026-11-15) | Bundled TopoJSON in `src/geo` | Adds install weight; irrelevant to 50-row metrics |
| `validateChart()` (never throws) | **Proven**, with a gap | `flint-chart/validate`; [#68](https://github.com/microsoft/flint-chart/issues/68) accepts unknown keys | No built-in repair loop; the host must re-prompt |
| Python package | **Roadmap** | PyPI 404; golden-fixture drift [#80](https://github.com/microsoft/flint-chart/issues) | Rules out backend compile |
| Performance claims | **None** | Benchmark runner "makes no performance threshold or speedup claim" | No browser benchmark published |
| Independent quality evidence | **None** | Only the authors' LLM-judged study | No human study |

Security hygiene is reasonable but incomplete. A grep of `flint-js` finds no `eval(` or `new Function`. Flint exposes an `expressionInterpreter` option so Vega can run without `unsafe-eval`. It also has four `innerHTML` sites that use an `escapeAttr()` helper or vega-tooltip's `sanitize` ([repo](https://github.com/microsoft/flint-chart)). Issue **#129, open since 2026-09-20, reports that "theme furniture geometry and the ECharts background option reach the SVG output unescaped"** ([issue #129](https://github.com/microsoft/flint-chart/issues/129)). The project is young and concentrated. Its public repo dates from 2026-05-13, it reached 1.0 on 2026-10-20, and about 60% of its commits come from one researcher, Chenglong Wang, before counting an alias. It has 4,650 stars and about 520k npm downloads in the month to 2026-12-19, much of it probably transitive. Breaking changes still ship in patch releases. The 1.2.2 changelog marks an interaction payload change as "**Breaking**" ([CHANGELOG](https://raw.githubusercontent.com/microsoft/flint-chart/main/CHANGELOG.md)).

## Data Formulator is Flint's parent application, and only its ideas are reusable

Data Formulator (DF) is where Flint came from. Until 2026-07-13 DF carried an in-tree library, `src/lib/agents-chart/`, a semantic-type compiler with Vega-Lite, ECharts and Chart.js back ends. Its README already said: "The LLM outputs only chart type, field assignments, and a semantic type per field… A deterministic compiler derives all low-level parameters". Commit `eaf9430` ("0.8 prep") deleted that library and replaced it with the npm dependency `flint-chart` ([data-formulator](https://github.com/microsoft/data-formulator)). DF now imports `assembleVegaLite`, `vlRecommendEncodings`, `vlAdaptChart`, `vlGetTemplateDef` and `THEME_PRESETS` from Flint. It renders **only through the Vega-Lite path**, using vega-embed on canvas, and pins `flint-chart >=0.5.0`, a pre-1.0 version ([package.json](https://github.com/microsoft/data-formulator/blob/main/package.json), [utils.tsx](https://github.com/microsoft/data-formulator/blob/main/src/app/utils.tsx)). DF is therefore evidence that Flint's Vega-Lite backend works in one real application from the same team. It is no evidence for the ECharts, Chart.js, Plotly or Excel backends.

DF's architecture is a monolith:

- **Frontend:** React 18, MUI 7, Redux and Vite.
- **Backend:** a Flask server, published on PyPI as `data_formulator` 0.8.0b1, which describes itself as a "research prototype" with "Development Status :: 4 - Beta".
- **Agent:** one tool-calling "AnalystAgent" via LiteLLM. It writes **pandas or DuckDB Python that the server executes**, and emits a compact `{chart_type, encodings, config}` plus per-field semantic types for Flint to compile ([pyproject.toml](https://github.com/microsoft/data-formulator/blob/main/pyproject.toml), [analyst/agent.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/analyst/agent.py)).

The default "local" sandbox is a multiprocessing worker guarded by CPython audit hooks. Audit hooks are defence in depth, not a security boundary. The Docker sandbox is opt-in and its command sets no `--network none` ([local_sandbox.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/sandbox/local_sandbox.py), [docker_sandbox.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/sandbox/docker_sandbox.py)). Connectors copy source data into a Parquet workspace, so queries run on that copy rather than under the caller's database role. Every one of those choices violates a Neuron rule: no eval or shell tools, model-written SQL never reaching a database directly, and the user's permissions as the ceiling.

| DF component | Reuse in Neuron? | Why |
|---|---|---|
| `visualize` tool contract and chart/semantic-type prompt reference (`analyst/skills/core/tools.json`, `SKILL.md`) | **Copy the shape (MIT), drop the `code` field** | It is the right division of labour: the model picks the encoding and code picks everything else ([tools.json](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/analyst/skills/core/tools.json)) |
| Derived-table provenance (`derive: {source, code, trigger, dialog}`) | **Borrow the data model** for "refine this chart" turns | It maps to a `parent_presentation_id` on Neuron's contract ([ComponentType.tsx](https://github.com/microsoft/data-formulator/blob/main/src/components/ComponentType.tsx)) |
| Chart restyle agent (`agent_chart_restyle.py`) | Pattern only | Neuron's restyle should be a deterministic contract edit, not an LLM rewriting style config |
| Analyst agent, sandbox, connectors, data threads UI, encoding shelf | **Reject** | Arbitrary Python execution, workspace data copies, and coupling to MUI and Redux on React 18 |
| Python chart semantics (`chart_semantics.py`) | Reject | It defers to Flint's TS as "the canonical source of truth" and pulls in about 12 database connectors |

DF's two peer-reviewed papers (VIS 2023, CHI 2025) are qualitative user studies with 10 and 8 participants. **Neither evaluates Flint or its semantic compiler** ([arXiv 2309.10094](https://arxiv.org/abs/2309.10094), [arXiv 2408.16119](https://arxiv.org/abs/2408.16119)). DF's open issues include small local models failing to produce code blocks (#180, #181, #362). That supports giving smaller models a constrained spec rather than free code ([issues](https://github.com/microsoft/data-formulator/issues)).

## Neuron's constraints, not chart quality, decide the outcome

### Five hard constraints and what each does to Flint

The comparison that matters is between each candidate and the system it must live in. A context note: Neuron has no chart library today. The web app is React 19.3, TypeScript 6, Vite 8, Tailwind 4 and shadcn/ui, and an assistant message renders the steps, the answer as Markdown, Sources, DataCards and the feedback bar ([ChatScreen.tsx](../web/src/features/chat/ChatScreen.tsx)).

**Constraint 1: the strict hosted CSP and its ban on inline styles.** The hosted policy generator emits `default-src 'none'`, `script-src 'self'`, `style-src 'self'`, `img-src 'self'` and `worker-src 'none'` ([web_headers.py](../scripts/web_headers.py)). A test forbids any `unsafe`, `data:` or `blob:` value ([test_web_headers.py](../tests/unit/test_web_headers.py)). A source scan over `web/src` bans `eval(`, `new Function`, `.innerHTML`, `dangerouslySetInnerHTML`, `createElement('style')`, `setAttribute('style')`, `.style.cssText`, `new Image` and `new Worker`.

The scan does not cover `node_modules`, so third-party code is governed only by the browser CSP, and that CSP has **never been enforced by a real browser against a deployed build** ([OPERATIONS.md](../OPERATIONS.md)). The 2026-11-12 proposal tested its assumptions against `web/nginx.conf`. That is the *local* policy, and it allows `style-src 'unsafe-inline'` and `img-src data:`, so it is weaker than the hosted one. This is the biggest correction to the earlier work.

Three practical consequences follow. These are inferences, to be verified in a browser:

- **Vega needs `vega-interpreter` with `ast: true`.** Flint supports this ([Vega interpreter docs](https://vega.github.io/vega/usage/interpreter/)).
- **Anything that injects a `<style>` element or parses `style="…"` markup is blocked.** This covers vega-embed's default stylesheet, vega-tooltip's default theme, and ECharts' HTML tooltips. Writes through CSSOM (`el.style.x = …`, React `style={{}}`) are allowed.
- **Flint's own `innerHTML` sites must not carry `style` attributes.** Nobody has checked whether they do.

**Constraint 2: result rows are never sent to the client.** `DataCitation` is `extra="forbid"`, with the comment "the result cells behind it are never sent". The tool artifact keeps all cells in `values` only for the numeric check, and strips them before the citation is built ([schemas/agent.py](../src/neuron_agent/schemas/agent.py), [tools/data_gateway.py](../src/neuron_agent/tools/data_gateway.py)). Every interactive chart, from Flint or anything else, needs rows in the browser. Server-side images are not a way around this: Markdown never loads images, `img-src 'self'` excludes the API origin and `data:` URLs, and parsing an SVG string into the DOM would need `innerHTML`. **Charts therefore require a contract change no matter which library is chosen.** The privacy delta is smaller than the rule suggests. The agent model already receives the full framed envelope, rows included, and sends it to the model provider. The browser belongs to the authenticated user whose database role produced those rows. But it is still a documented rule, and it needs an explicit ADR amendment.

**Constraint 3: the 50-row, 12 KB cap.** `AskRequest.max_rows` defaults to 20 and stops at 50. The envelope is capped at 12,000 bytes and 256 characters per cell, and rows are dropped from the end with `truncated` set ([envelope.py](../src/neuron_agent/data_gateway/envelope.py), [contract.py](../src/neuron_agent/data_gateway/contract.py)). Fifty rows is enough for KPI tiles, ranked bars and 12 months × 4 regions. It is not enough for scatter plots of raw records, histograms or dense time series. Most of Flint's differentiators assume more data or more complexity than Neuron will ever send: elastic overflow budgets, 36-panel facets, 100,000-row validation, maps and Sankeys. At 50 rows and roughly eight chart types, Neuron sits in the region where Flint's own study shows ties.

**Constraint 4: ADR 0016 decision 10.** It makes the structured-data handoff's "Deliberately not built" list part of the decision, and that list includes "Charts, dashboards, scheduled reports, forecasting" ([ADR 0016](../docs/decisions/0016-structured-data-gateway.md), [handoff](../docs/research/data-analytics/proposals/STRUCTURED_DATA_DECISION_AND_HANDOFF.md)). Shipping charts on gateway data is therefore a change to an accepted decision, not just an additive stream field. The gateway itself is off by default, experimental and unreleased. "No hosted deployment is planned (owner decision, D43, 2026-12-08)."

**Constraint 5: the owner's own timing.** On 2026-12-20 the owner reviewed Data Gateway follow-ups and listed "charts and SQL workspace" under "Rejected or deferred". The reasoning was that gateway work is "only worth doing if structured data matters for demos or a later release". This comes from the user's Claude Code memory note `project_data_gateway_next_steps.md`, not from a repo file. No roadmap release or backlog story mentions charts, and the only code-execution chart item is P2 backlog RAG-12.02, which needs an ADR and owner approval ([ROADMAP.md](../docs/ROADMAP.md), [RAG backlog](../docs/product/NEURON_RAG_PRODUCT_BACKLOG.md)).

### Feasibility matrix

| Requirement | Flint (React, Vega-Lite backend) | Hand-mapped Vega-Lite runtime | ECharts modular, canvas | Recharts (React SVG) |
|---|---|---|---|---|
| No `unsafe-eval` | Needs `expressionInterpreter` (supported) | Needs `vega-interpreter` + `ast:true` (documented) | Native: no eval if options hold no functions | Native |
| No inline `<style>` or `style=` markup | **Unverified**: Flint `innerHTML` sites, vega-tooltip default style, open #129 | Avoid vega-embed and vega-tooltip; draw tooltips in React | HTML tooltip markup at risk; `renderMode:'richText'` avoids it | Styles via React props (CSSOM); **check any `<style>` injection in wrappers** |
| `worker-src 'none'` | No workers known | None | None in canvas mode | None |
| Zero network requests | Documented: never fetches remote URLs | None | None | None |
| Bundle (gzip, full builds measured) | Unmeasured; 68.6 MB install pulls all 4 libraries | ~276 KB (vega 175 + vega-lite 79 + embed 22) | ~164 KB "simple" build; less if modular | ~177 KB UMD unminified; ESM smaller |
| A11y | Opt-in keyboard and screen-reader preset (VL only) | SVG output with ARIA (unverified) + table | Canvas is opaque; `aria` component generates a description | SVG DOM; text visible to assistive tech |
| npm 90-day rule | Package name first published 2026-06-27: passes | Passes | Passes | Passes |
| Licence gate (AGPL/GPL denied) | MIT | BSD-3 | Apache-2.0 | MIT |
| Lock-in if dropped | Low, because output is Vega-Lite | Low | Low | Low |

Sources: bundle sizes measured from jsDelivr builds on 2026-12-20 ([jsDelivr](https://cdn.jsdelivr.net/npm/)); ECharts security and accessibility from the [ECharts security guide](https://echarts.apache.org/handbook/en/best-practices/security) and the [ECharts aria guide](https://echarts.apache.org/handbook/en/best-practices/aria); dependency and licence gates from [check_new_npm_dependencies.py](../scripts/check_new_npm_dependencies.py) and [pr-scans.yml](../.github/workflows/pr-scans.yml). Today's whole web app is about 190 KB of gzipped JavaScript. Any renderer must therefore be lazy-loaded into its own Rolldown chunk, the way `markdown` and `radix` already are ([vite.config.ts](../web/vite.config.ts)).

### Why the LLM should not write chart specs at first

Neuron's models are heterogeneous. The default is `openai:gpt-5.4-mini`. The gateway's measured deployment model is the NVIDIA free tier's Nemotron 3 Ultra, and OpenAI-compatible self-hosting is supported. Structured output is `AgentAnswer` with **two retries before a hard `structured_output_error`**, and a default `max_output_tokens` of 2,000 ([settings.py](../src/neuron_agent/config/settings.py), [models/factory.py](../src/neuron_agent/models/factory.py)). A model that retypes 50 rows into a spec spends output budget, risks value drift that the numeric check would then flag, and raises structured-output failures.

Neuron's citation pattern already solves this. The model emits only an id. The server resolves it from the tool artifact, which the model never sees, and attaches validated fields to `final` ([main_graph.py](../src/neuron_agent/graphs/main_graph.py)). Charts should follow the same pattern. Rules in code pick the default chart from column types and `semantic_ref`/`time_grain`, and the model contributes at most a 30 to 60 token hint that names a `query_id` and column names.

**Steelman for Flint.** Flint's edge grows on weaker models, and Neuron runs weaker models. If model-proposed charts are ever needed, Flint's IL is the best-evidenced format for them. That is exactly why Flint keeps a reserved slot in phase 3, rather than being dropped.

## Industry leaders ship constrained, data-bound specs or native visuals, not free code

Three camps exist, and the pattern for a product like Neuron is clear:

- **General assistants have the model write and run code.** ChatGPT runs pandas and Matplotlib, with interactive views only for bar, line, pie and scatter ([OpenAI Help](https://help.openai.com/en/articles/8437071-data-analysis-with-chatgpt)). Gemini in Sheets returns static images that are "not connected to source data" and cannot be edited ([Google Workspace Updates](https://workspaceupdates.googleblog.com/2025/01/generate-charts-and-insights-with-gemini-google-sheets.html)). Perplexity Labs builds assets through runs of about 10 minutes ([TechCrunch](https://techcrunch.com/2025/05/29/perplexitys-new-tool-can-generate-spreadsheets-dashboards-and-more/)). Claude uses a JavaScript analysis tool, artifacts and Beta inline visuals ([Claude blog](https://claude.com/blog/claude-builds-visuals)).
- **Data platforms built for embedding have the model emit a Vega-Lite spec.** Google's Conversational Analytics API returns Vega-Lite JSON ([Google Cloud](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/render-visualization)). Snowflake CoWork generates Vega-Lite and lets admins merge a partial `vega_template` deterministically into every chart ([Snowflake docs](https://docs.snowflake.com/user-guide/snowflake-cortex/snowflake-cowork/chart-customization)).
- **BI incumbents map answers onto native visual objects.** Examples are Power BI Copilot ([Microsoft Learn](https://learn.microsoft.com/power-bi/create-reports/copilot-reports-overview)), the Fabric data agent's "Fabric Visuals" ([Microsoft Learn](https://learn.microsoft.com/fabric/data-science/data-agent-visuals)), Databricks Genie ([Databricks docs](https://docs.databricks.com/aws/en/genie/talk-to-genie)), Tableau's Pulse agent ([Tableau Help](https://help.tableau.com/current/online/en-us/pulse_ask_discover_qa.htm)) and ThoughtSpot Spotter ([ThoughtSpot docs](https://docs.thoughtspot.com/cloud/10.15.0.cl/spotter-getting-started)).

| Product | How charts are made | Renderer (public) | Refinement | Trust signals | Limits worth copying |
|---|---|---|---|---|---|
| ChatGPT | Python code execution | Matplotlib image; interactive for 4 types | Follow-up prompt | Code visible | No network in the sandbox |
| Claude | JS analysis tool, artifacts, inline visuals (Beta 2026-03) | Not officially disclosed | Follow-up prompt | Code in artifacts | Inline visuals are "temporary" |
| Copilot in Excel | Agent Mode builds native objects | Native Excel charts and PivotTables | Native editing + prompt | Changes visible in workbook | GA January 2026 ([Microsoft Support](https://support.microsoft.com/office/agent-mode-in-excel-a2fd6fe4-97ac-416b-b89a-22f4d1357c7a)) |
| Power BI Copilot | Native visuals, DAX | Power BI | Native + prompt | Verified answers | Ignores the report's active filters; Q&A retiring December 2026 |
| Fabric data agent | Agent picks the chart | Fabric Visuals; **spec in run steps** | Prompt only | Steps + SQL/DAX/KQL | **9 types, 200-row silent truncation, no styling** |
| Gemini in Sheets | Python execution | Static image | Regenerate only | Show code | Disconnected from data |
| Looker / CA API | Sub-agent runs Python **to emit Vega-Lite** | Vega-Lite JSON or SVG | Prompt | LookML semantic model | Only 3 types "fully supported"; 5,000 rows ([Looker docs](https://docs.cloud.google.com/looker/docs/studio/conversational-analytics-looker)) |
| Perplexity | Code (Labs); finance charts (Computer) | TradingView Lightweight Charts | Zoom/pan | Web citations | Finance-specific ([FX News Group](https://fxnewsgroup.com/forex-news/platforms/perplexity-computer-integrates-tradingviews-lightweight-charts/)) |
| Tableau Pulse agent | Native viz over governed metrics | Tableau | Suggested follow-ups | Cites sources for every insight | Tableau+ only |
| Snowflake CoWork | Agent emits Vega-Lite; MapSpec for maps | Vega-Lite + `vega_template` merge | Prompt | Semantic views, verified queries | Free-text styling is "best effort" |
| Databricks Genie | SQL → native viz + table | AI/BI native | **Editable filter chips**, chart-type edit | Show SQL, **Trusted** label, feedback | Results persist 30 days |
| ThoughtSpot Spotter | Search tokens → native answer | ThoughtSpot | Token-change highlights | Visible tokens, editable formulas | Pin to Liveboard |

Five lessons transfer to Neuron:

- **Query and presentation are separate everywhere.** Products run governed SQL, aggregate, cap and disclose, then pick a visual.
- **Vocabularies are deliberately small** for reliability: Fabric has 9 types and Looker fully supports 3.
- **Deterministic refinements beat LLM round trips.** Genie's editable filter values re-query without another model turn.
- **Theming is deterministic.** Snowflake's template merge styles charts without trusting the model with styling.
- **Pinning and dashboards belong to BI platforms.** ChatGPT, Claude, Gemini and Perplexity do not pin to live dashboards.

Neuron's DataCards already carry the industry trust bundle: SQL, a Certified or Exploratory label, "Ran as", row count, truncation and the numeric check ([DataCards.tsx](../web/src/features/chat/DataCards.tsx)). A chart should sit inside that card, not replace it. None of the leaders uses Flint publicly. Wren AI, a production text-to-SQL chat product, moved new projects from Vega-Lite to ECharts ([Wren AI docs](https://wrenai.readme.io/reference/cloud_chart_generation)). That is the strongest market signal that the renderer choice matters less than owning the contract.

## Alternatives converge on one hybrid: Neuron's spec, Vega-Lite runtime, Flint as an optional compiler

### How the options compare

| Option | Licence | Spec form | Bundle (gzip) | CSP fit | LLM evidence | Verdict for Neuron |
|---|---|---|---|---|---|---|
| **Flint** 1.2.2 | MIT | Small JSON IL → native specs | Unmeasured; pulls all backends | Inherits its backend; #129 open | +0.4–0.6/20 vs DirectVL, authors' study | Optional compiler later, not the contract |
| **Vega-Lite** 6.5 / Vega 6.4.3 | BSD-3 | Declarative JSON with an official JSON Schema | ~276 KB | Needs interpreter; avoid vega-embed and vega-tooltip default styles | 79–87% accuracy with GPT-3.5/4-class models; ~0% render errors with validate-and-repair ([VegaChat](https://arxiv.org/html/2601.15385v1)) | **First runtime** |
| **ECharts** 6.1.0 | Apache-2.0 | JSON options; functions allowed, no official schema | ~359 KB full, ~164 KB simple | Canvas + `richText` tooltips; "cannot properly sanitize untrusted inputs"; CVE-2026-45249 fixed in 6.1.0 ([ECharts security](https://echarts.apache.org/handbook/en/best-practices/security)) | No direct benchmark | **Named fallback** if Vega fails the spike |
| **Plotly.js** 4.3.1 | MIT | JSON figure | ~1,445 KB full, ~390 KB basic | Policy targets "data from trusted sources" ([plotly SECURITY.md](https://unpkg.com/plotly.js@4.1.1/SECURITY.md)) | None | Reject: weight and trust model |
| **Chart.js** 4.6.3 | MIT | JS config with callbacks | ~73 KB | Canvas, fine | None | Viable but thin; no SVG export |
| **Observable Plot** 0.6.19 | ISC | JS API, not JSON; pre-1.0 | ~67 KB + d3 89 KB | Fine | None | Reject as LLM target; not serialisable |
| **Highcharts** 13.1.1 | Proprietary; commercial licence needed | JSON-like + callbacks, HTML labels | ~99 KB | Labels carry HTML ([Highcharts security](https://highcharts.com/docs/chart-concepts/security)) | None | Reject on licence |
| **Recharts** 3.11.3 | MIT | React components | ~177 KB UMD | React-native styling | None | Viable hand-mapped renderer; not a spec format |
| **AntV GPT-Vis** 1.6.0 | MIT | JSON or Markdown DSL | ~704 KB | Unassessed | None | Reject: weight |
| **Python code** (LIDA, Chat2VIS) | Various | Executed code | n/a | Needs a sandbox | 58–75% pass ([VisEval](https://arxiv.org/html/2407.00981v2)) | Reject: no-eval rule |

Version and licence data come from the npm registry on 2026-12-20 ([npm](https://registry.npmjs.org/)), and Highcharts' commercial terms from its [EULA](https://shop.highcharts.com/license-eula).

### Why the first runtime is Vega-Lite and not Flint

The recommendation is a **hybrid with one runtime and replaceable compilers**. Neuron owns `presentation 1.0`. A small TypeScript compiler in `web/src/features/charts/` maps it to Vega-Lite. Vega runs that spec under `vega-interpreter`, and the tooltip is drawn by a React component. Vega-Lite wins the runtime slot for five reasons:

- **The industry chose it for embedding.** Google, Snowflake CoWork, Snowflake Dashboards, VegaChat and Data Formulator all use it.
- **It has an official JSON Schema**, which lets a test check every compiled spec.
- **Neuron writes the spec, not the model.** Neuron's own compiler emits it, so no model-written expressions exist, and Vega's expression-XSS history stops being a model-facing attack surface.
- **The bundle fits the budget.** About 276 KB sits inside the proposal's 400 KB lazy-chunk budget.
- **It is Flint's most mature backend.** If phase 3 ever wants Flint, it plugs in as a second compiler (`presentation → ChartAssemblyInput → Vega-Lite`) and feeds the very same runtime, tooltip and accessibility wrapper.

Flint then costs one adapter file instead of a renderer migration. The opposite ordering, Flint first, would ship 153k lines of compiler, four transitive rendering libraries and an open escaping issue to draw eight simple chart types.

ECharts is the named fallback. If the Vega stack cannot render under the hosted CSP without style injection, a modular canvas ECharts build with `richText` tooltips, no function-valued options and the `aria` component is the next arm. It has the precedent of Wren AI's switch.

## Integration blueprint: architecture, payload, components and a three-day proof

### Target architecture

```mermaid
flowchart TB
  subgraph Browser["web/ (React 19, hosted CSP)"]
    CS[ChatScreen.tsx] --> DC[DataCards]
    DC --> DR["DataResult (lazy chunk)<br/>table ⇄ chart toggle"]
    DR --> RU[rules.ts<br/>default chart from column roles]
    DR --> AD["renderer adapter<br/>supports() / render() / toPng()"]
    AD --> VLC["compile.ts<br/>presentation → Vega-Lite"]
    AD -. phase 3 option .-> FL["flint adapter<br/>presentation → ChartAssemblyInput → Vega-Lite"]
    VLC --> VR["vega View<br/>vega-interpreter, ast:true<br/>React tooltip, no vega-embed"]
    FL -.-> VR
  end
  subgraph API["FastAPI / AgentService / StateGraph"]
    AG[agent: create_agent + AgentAnswer] --> GS[_citation_stamp]
    GS --> VAL["validate presentations<br/>query_id + columns exist, enums, masked never encoded"]
    VAL --> FIN["final event (+ data_results, + presentations)"]
  end
  subgraph Tools["tools/ (read-only)"]
    DGT[data tools] --> ART["ToolMessage artifact<br/>values, columns, rows (never shown to model as artifact)"]
  end
  subgraph GW["neuron-data-gateway (separate process)"]
    ENV["Envelope: columns(type, semantic_ref, masked),<br/>rows ≤50, ≤12 KB, truncated"]
  end
  GW --> DGT
  ART --> GS
  FIN -- SSE --> CS
```

```mermaid
sequenceDiagram
  participant U as User
  participant W as Web client
  participant S as AgentService
  participant A as Agent (model)
  participant T as Data tool
  participant G as Data Gateway
  U->>W: "Net sales by month per region this year?"
  W->>S: POST /v1/agent/stream
  S->>A: run
  A->>T: query_metric(metric, dimensions, time_grain=month)
  T->>G: QueryMetricRequest (caller's role)
  G-->>T: Envelope q_7f3a: 3 columns, 36 rows
  T-->>A: framed envelope (data, not instructions)
  Note over T,S: artifact keeps columns + rows keyed by query_id
  A-->>S: AgentAnswer(answer, data_citations=[q_7f3a], chart_hint? [phase 3])
  S->>S: validate citations, numeric check, build data_results from artifact, rules or validated hint → presentations
  S-->>W: final {answer, data_citations, data_results, presentations}
  W->>W: lazy-load chart chunk, compile to Vega-Lite, render; table always available
  U->>W: switch to bar / swap axes (no model call)
```

### Sample Neuron chart spec and `final` payload

The contract keeps the 2026-11-12 shape and adds three fields: `source` (`rules` or `model`), an optional `parent_presentation_id` for refinements (borrowed from DF's provenance model), and column hints. All three are additive under stream protocol version 1 ([ADR 0005](../docs/decisions/0005-conversation-state-and-streaming.md)).

```json
{
  "event": "final",
  "data": {
    "answer": "Net sales grew in all three regions; EMEA led in every month from March.",
    "data_citations": [
      {
        "query_id": "q_7f3a",
        "source_id": "acme_sales",
        "trust": "certified",
        "executed_as": "analyst_ro",
        "row_count": 36,
        "truncated": false,
        "masked_columns": []
      }
    ],
    "data_results": [
      {
        "result_schema_version": 1,
        "query_id": "q_7f3a",
        "columns": [
          {"name": "month", "type": "date", "role": "time", "grain": "month", "semantic_ref": "calendar.month", "masked": false},
          {"name": "region", "type": "string", "role": "dimension", "semantic_ref": "geo.region", "masked": false},
          {"name": "net_sales", "type": "number", "role": "measure", "unit": "EUR", "format": "currency", "semantic_ref": "metric.net_sales", "masked": false}
        ],
        "rows": [["2026-01-01", "EMEA", 1204500.0], ["2026-01-01", "APAC", 803100.0]],
        "row_count": 36,
        "truncated": false
      }
    ],
    "presentations": [
      {
        "presentation_version": "1.0",
        "presentation_id": "p_1",
        "parent_presentation_id": null,
        "query_id": "q_7f3a",
        "source": "rules",
        "kind": "chart",
        "chart": {"type": "line", "x": "month", "y": ["net_sales"], "series": "region", "sort": {"by": "x", "order": "asc"}},
        "title": "Net sales by month and region"
      }
    ],
    "numbers_checked": 3,
    "numbers_unmatched": [],
    "citation_schema_version": 1
  }
}
```

Server validation drops a presentation and falls back to the table in five cases:

- the `query_id` is not in this run's artifacts;
- a column does not exist in that result;
- a column is masked;
- the `type` is outside the eight-value enum (`bar, grouped_bar, stacked_bar, line, area, scatter, pie, heatmap`);
- the title is over 120 characters, or the answer has more than 3 charts or 12 series.

The model never supplies `rows`. They come from the artifact, so chart numbers always equal query numbers, which is the same philosophy as ADR 0016 decision 9.

A phase 3 model hint, if one is ever enabled, stays tiny and comes after `answer` in `AgentAnswer`. It must never contain an `answer` key, because the token-preview extractor assumes `AgentAnswer` is flat ([streaming.py](../src/neuron_agent/services/streaming.py)):

```json
{"chart_hint": {"query_id": "q_7f3a", "type": "bar", "x": "region", "y": ["net_sales"]}}
```

### Renderer adapter and the CSP-safe Vega path

The browser side is one folder with one interface, `supports(type)`, `render(element, presentation, result, theme)` and `toPng()`, as the 2026-11-12 proposal specified. The Vega adapter avoids vega-embed and vega-tooltip because both inject styles. It builds the View directly, using the interpreter pattern from the Vega documentation ([Vega interpreter docs](https://vega.github.io/vega/usage/interpreter/)):

```ts
// web/src/features/charts/vega/render.ts  (sketch; verify under hosted CSP in the spike)
import { compile } from "vega-lite";
import { parse, View } from "vega";
import { expressionInterpreter } from "vega-interpreter";
import { toVegaLite } from "./compile"; // presentation 1.0 + data_result → Vega-Lite (data as values)

export async function render(el: HTMLElement, p: Presentation, r: DataResult, theme: Theme) {
  const vl = toVegaLite(p, r, theme);                 // no expr, no URLs, no HTML, labels as data
  const runtime = parse(compile(vl).spec, undefined, { ast: true });
  const view = new View(runtime, { expr: expressionInterpreter, renderer: "svg", container: el, hover: true });
  view.addEventListener("mousemove", (_e, item) => setTooltip(item?.datum)); // React/Radix tooltip, displaySafe text
  await view.runAsync();
  return view;
}
```

If phase 3 adds Flint, the adapter changes in one place. `toVegaLite` gains a sibling that builds `{data:{values}, semantic_types, chart_spec:{chartType:'Line Chart', encodings:{x:'month', y:'net_sales', color:'region'}}, theme_spec:'neuron'}`. The semantic types come from the column hints (`grain: month` → `YearMonth`, measures → `Quantity`; check exact names against `semantic-types.ts`), never from the model. It calls `assembleVegaLite` and hands the result to the same `View`.

### A practical proof of concept: three days, no product code

The proof is the 2026-11-12 spike plan, corrected for the hosted CSP. **Spike A (browser fit, 1 day).** Work in a throwaway branch and serve `web/` with the exact `scripts/web_headers.py` policy in Playwright. Render a recorded `final` fixture, built from an existing Acme or HR demo answer, through three arms:

- the hand-mapped Vega path above;
- `flint-chart/react` with `expressionInterpreter`;
- modular ECharts canvas with `richText` tooltips.

An arm passes on four conditions: zero CSP violation reports; a lazy chunk under 400 KB gzip; zero network requests in `security/network.test.tsx`; and ten hostile payloads (script in labels, `javascript:` strings, bidi text, 256-character cells, a masked column named in the spec) producing no execution and no broken layout.

**Spike B (quality, 2 days).** Take 20 real gateway questions and compare rules, Flint and direct Vega-Lite on the deployment model, rated blind. Keep the 2026-11-12 thresholds: Flint must beat direct Vega-Lite by 2 or more, or match it with 40% fewer tokens, and rules that reach 17 of 20 ship first. Spike B runs only when phase 3 is triggered. Spike A is the only one needed to unblock phases 1 and 2.

## Business evaluation and product value hinge on the answer card, not the renderer

### Technical and business scorecard

| Dimension | Flint | Recommended hybrid (Neuron contract + Vega-Lite) |
|---|---|---|
| Performance | No published numbers; compile per render; 100k-row validator | ≤50 rows, so rendering is not a bottleneck; interpreter is ~10% slower, which is irrelevant at this scale |
| Scalability | Overflow handling and facets | Bounded by gateway caps by design; aggregation stays in SQL |
| Reliability | `validateChart` never throws; #68 lets unknown keys through | Server-side closed schema with Pydantic tests; table fallback on any drop |
| Security | No eval; 4 `innerHTML` sites; #129 open | No model-written spec fields beyond enums and column names; hostile-payload test is permanent |
| Privacy | Hosted MCP at `flint.data-formulator.ai` would receive data; the library is local | Rows only to the authenticated user; nothing new leaves the origin |
| Accessibility | Opt-in, Vega-Lite only | Table alternative always present; SVG + `role="img"` + text summary; axe on wrapper and table, contrast in Playwright ([ADR 0010](../docs/decisions/0010-user-application.md)) |
| Maintainability | ~1 core maintainer; breaking changes in patches | ~4 small files owned by Neuron; Vega org actively releasing (vega 6.4.3, 2026-12-16) |
| Licensing | MIT | BSD-3 |
| Production readiness | 1.x for two months; DF is its only known product user, on pre-1.0 | Vega-Lite is in production at Google and Snowflake |
| Vendor dependency | Microsoft Research team, no SLA | Open-source Vega org; renderer swappable behind the adapter |

### What charts would unlock for users

The most valuable experiences need no Flint at all, and they line up with what Genie and ThoughtSpot prove users want:

- **An answer card that pairs the table with SQL and provenance.** The table half needs only the rows contract change.
- **A chart picked by rules from column roles.**
- **One-click chart-type, axis and sort switches**, computed in the browser without a model call.
- **PNG and CSV export.** CSV needs the formula-injection guard, and PNG must avoid `new Image` with `data:` or `blob:` URLs.

**Conversational refinement** ("make that a bar chart", "only EMEA") then becomes a contract edit with `parent_presentation_id`. When the request changes the data, the agent makes a new `query_metric` call with a filter, which works like Genie's editable filter chips.

**Drill-down** in this design means a click on a bar emits a semantic event, and the client turns that event into a suggested follow-up question. That works with any renderer. Flint's 23 interaction presets would make the event plumbing tidier, but they do not remove the round trip, because the 50-row cap means the drilled data is never already in the browser.

**Multi-chart exploration** means up to 3 charts per answer, which is feasible. **Dashboards and pinned charts** need persisted specs, query references and re-execution under the viewer's identity. That means ADR 0002 persistence, an ADR 0003-style audited mutating endpoint, and a reversal of the BI-front-end exclusion. They are a different product and stay out of scope.

Flint adds clear value in exactly two places: native editable Excel chart export, and themed, publication-grade styling across many chart types. Neither is a current requirement.

### Risks and limitations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Hosted CSP blocks the renderer's styles (vega-embed, vega-tooltip, ECharts HTML tooltips, Flint `innerHTML`) | High if untested | Charts break only in production; there is no hosted browser test today | Spike A under `web_headers.py`; avoid style-injecting helpers; Playwright CSP-violation test in CI |
| Rows-to-client contract change is mis-scoped | Medium | Rule erosion; masked data exposure | ADR amendment that names masked columns as non-encodable and never sent; additive fields only |
| Thread reload shows a card but no chart (artifacts are not checkpointed) | Certain | UX gap | Phase 1 shows "chart available in live answers"; persistence only through a later ADR |
| 50-row truncation silently distorts a chart | Medium | Trust loss (the Fabric 200-row criticism) | Show the `truncated` badge on the chart itself; refuse line charts over truncated time series |
| Flint churn (breaking patches, single maintainer) | High | Adapter rework | Flint sits only behind the adapter; pin exact versions; the kill criteria stand |
| Flint #129 unescaped SVG values | Open today | XSS class issue | Kill criterion: no Flint while #129 is open |
| Model-proposed charts fail structured output | Medium on free tier | Whole answer fails after 2 retries | Rules first; hint stays optional and is dropped, never retried |
| Scope creep toward a BI front end | Medium | Violates ADR 0016 decision 10 | Phase gates below; dashboards excluded |

Flint is the wrong choice whenever any of these hold: the data source is capped at 50 rows; the vocabulary is under ten chart types; the host forbids inline styles and has never tested in a hosted browser; the team needs a stable 1.x API; or the backend is Python and must stay chart-free. All five hold for Neuron.

## The 2026-11-12 proposal: confirmed, amended and overturned

| Element of the 2026-11-12 decision | Ruling | New evidence |
|---|---|---|
| Neutral Neuron-owned contract, swappable renderers | **Confirmed** | Flint 1.2.2 still makes breaking changes in patch releases; the industry ships constrained specs |
| Spec names `query_id` and columns, never values | **Confirmed** | It matches the citation pattern and numeric check; 2,000-token output budget |
| Rules before the model | **Confirmed, strengthened** | Flint ties on simple charts; at ≤50 rows nearly all charts are simple |
| Skip `flint-chart-mcp`, no backend images, no generated chart code | **Confirmed** | Markdown blocks images; `img-src 'self'`; stdio-only MCP; DF's sandbox model |
| "Adopt Flint later as the **first** optional renderer" | **Amended** | First runtime is a hand-mapped Vega-Lite path (ECharts fallback); Flint becomes an optional *compiler* into that runtime in phase 3 only |
| "Today's CSP" means `web/nginx.conf` | **Amended** | The binding policy is the hosted `web_headers.py`: `style-src 'self'`, `img-src 'self'`, `worker-src 'none'`; Spike 2 must use it |
| Rows reach the browser via an ADR 0005 amendment | **Amended** | Also needs an ADR 0016 amendment: decision 10's "Charts… deliberately not built" and the "cells never sent" rule |
| Limit of 2,000 points per chart | **Amended** | The effective ceiling is 50 rows and 12 KB per result; upload tables give 200 rows |
| Flint has "no documented" accessibility; themes apply to Vega-Lite and Plotly only | **Amended** | Accessible navigation now exists (opt-in, Vega-Lite only); ECharts theming is still open (#132); backends are now hard dependencies (68.6 MB install) |
| Kill criterion "#129 still open at adoption time" | **Triggered today** | #129 has been open since 2026-09-20 |
| Roadmap: ship charts "with governed metrics" after the gateway MVP | **Overturned** | Owner deferred "charts and SQL workspace" on 2026-12-20; gateway unreleased with no hosted deployment (D43). Charts move to trigger-only |

## Decision: NO-GO now, GO on trigger for the hybrid, Flint held in reserve

**Decision.** NO-GO on building charts in the current cycle. NO-GO on Flint as a contract, a committed dependency or the first renderer. Conditional GO on the hybrid architecture: a Neuron-owned `presentation 1.0` contract, rules-first selection, and one Vega-Lite runtime under `vega-interpreter` with React tooltips, with ECharts as the fallback and Flint as a reserved phase 3 compiler. The GO activates only when one of three triggers fires:

- the owner reverses the 2026-12-20 deferral because structured data becomes a demo or release priority;
- the Data Gateway gets a release decision that replaces D43;
- uploaded-table answers, which shipped in v1.4.0, show demand for visual answers.

The justification is that Neuron's constraints neutralise Flint's advantages. Its measured quality edge is small and lives in complex charts and large data, which Neuron cannot send. Its costs land exactly where Neuron is strict: style handling under the hosted CSP, an open escaping issue, a single maintainer and breaking patches.

```mermaid
flowchart LR
  T0["Today: deferred<br/>(owner, 2026-12-20)"] -->|trigger fires| P0["Phase 0 · 3 days<br/>Spike A under hosted CSP<br/>ADR: amend 0016 dec. 10 + cells rule,<br/>0005 stream, 0010 web"]
  P0 -->|Spike A passes| P1["Phase 1 · ~3 PRs<br/>data_results on final<br/>answer card with table + CSV<br/>no chart library yet"]
  P1 --> P2["Phase 2 · ~4 PRs<br/>presentation 1.0 + server validation<br/>rules.ts, Vega-Lite adapter (lazy)<br/>type/axis switch, PNG, a11y + hostile tests"]
  P2 -->|model charts needed| P3["Phase 3 · on trigger<br/>chart_hint in AgentAnswer<br/>Spike B: rules vs Flint vs direct VL<br/>Flint compiler only if it wins and #129 closed"]
  P3 -.->|separate ADRs| P4["Not planned<br/>pinning, dashboards,<br/>cross-filtering, BI front end"]
```

**Complexity estimate (judgement):**

| Phase | Work | Estimate |
|---|---|---|
| Phase 0 | Spike A + ADR text | 3 to 4 days |
| Phase 1 | Artifact keeps columns and rows; `data_results` on `final` and in history; client parser; table component | 3 PRs under 400 lines each, about 1 week |
| Phase 2 | Contract, Pydantic validation and schema tests; rules engine; Vega adapter; lazy chunk; axe, Playwright contrast and CSP tests; renderer-off config | 4 to 5 PRs, about 2 weeks |
| Phase 3 | Hint field, Spike B, optional Flint adapter | About 1 week if pursued |

Phases 1 and 2 together are a **medium** effort of about 3 to 4 engineer-weeks. Most of the risk is in the CSP verification, not in charting code. Every phase keeps the 2026-11-12 acceptance criteria:

- the backend has no chart-library dependency;
- a mismatched `query_id` or column falls back to the table;
- unknown fields are rejected;
- the new fields are additive;
- turning charts off leaves the card working;
- swapping the renderer touches one folder;
- the hostile-payload test is permanent;
- every chart has a table alternative.

## Conclusion

The question "is Flint better at charts?" turns out to be the wrong unit of analysis for Neuron. Flint is a better *authoring language for models* on complex charts. Neuron's design deliberately keeps models out of chart authoring, caps data at 50 rows and runs under a CSP that no chart stack has yet been tested against. In that setting, the differentiating asset is the contract and the server-side validation that ties every plotted number to a cited, role-scoped query. The renderer is a replaceable detail. Choosing Vega-Lite as the runtime keeps Flint one adapter away, rather than one migration away, which is the cheapest way to keep its upside without inheriting its youth.

The more consequential finding is about sequencing, not libraries. The first visible user value is the table inside the answer card, and that requires reversing "cells are never sent" and amending ADR 0016 decision 10. Those are owner-level governance decisions that no charting library can make easier. When the owner lifts the 2026-12-20 deferral, the work should begin with that ADR and a one-day hosted-CSP spike, not with a dependency.
