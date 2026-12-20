# Microsoft Flint (flint-chart): what it is, how it works inside, how mature it is

All facts dated 2026-12-20 unless stated. "Verified in code" means read in a clone of `microsoft/flint-chart` at its `main` HEAD (last commit 2026-12-16, "[deploy] Merge pull request #199 from microsoft/dev"), cloned to the scratchpad and never built or run. Repo: [github.com/microsoft/flint-chart](https://github.com/microsoft/flint-chart). Note: the GitHub repo-level REST API (stars, contributors) was blocked for this session; counts below come from the GitHub search API, the npm registry and `git log` on the clone.

## 1. Identity: what "Flint" is

### Takeaway
"Flint" (also "Flint Chart") is a real, single Microsoft Research project: the MIT-licensed repo `microsoft/flint-chart`. It ships as the npm packages `flint-chart` (compiler, renderers, React components) and `flint-chart-mcp` (an MCP server), both at 1.2.2. It is a separate repo from Data Formulator, but it came out of that team, and Data Formulator now uses it as its chart engine.

### Cited Findings
- A GitHub search of microsoft-owned repos for "flint" returns one visualization repo: `microsoft/flint-chart`, created 2026-05-13, MIT, 4,650 stars as of 2026-12-20, described as "Flint is a visualization language that lets AI agents reliably create expressive, good-looking charts from simple, human-editable chart specs." — [GitHub repo](https://github.com/microsoft/flint-chart). No other Microsoft visualization project named Flint turned up. A related MSR blog post is titled "Flint-interactive" and covers the same project's interaction layer — [MSR blog](https://microsoft.com/en-us/research/blog/flint-interactive-a-language-for-creating-interactive-data-visualizations).
- Git history starts at 2026-02-13 ("library rename"), so the code is older than the public repo, which was created 2026-05-13. The clone has 965 commits. Verified with `git log` on the clone — [repo](https://github.com/microsoft/flint-chart/commits/main).
- Tags and dates (verified with `git log` per tag): 0.1.1 (2026-06-27), 0.2.1 (07-13), 0.3.0 (07-19), 0.4.0 (07-24), 0.5 (08-05), 0.5.1 (08-13), 1.0 (2026-10-20), 1.1 (11-15), 1.2 (12-06). The changelog adds 1.2.1 (2026-12-06, a security and maintenance release) and 1.2.2 (2026-12-16). It also says 0.2.1 and 0.2.2 were not published to npm — [CHANGELOG](https://raw.githubusercontent.com/microsoft/flint-chart/main/CHANGELOG.md).
- npm registry data: `flint-chart` was first published 2026-06-27 (0.1.0) and its latest is 1.2.2 (2026-12-16). Downloads from 2026-11-20 to 2026-12-19: 519,903 for `flint-chart` and 12,392 for `flint-chart-mcp`. Some of this is probably transitive, for example through Data Formulator (inference) — [npm flint-chart](https://www.npmjs.com/package/flint-chart), [npm flint-chart-mcp](https://www.npmjs.com/package/flint-chart-mcp).
- The MSR blog post "Flint: A visualization language for the AI era" was published 2026-07-08. Its authors are Chenglong Wang, Alper Sarikaya, Scott Tsukamaki, Michel Galley and Jianfeng Gao. It says Flint powers Data Formulator — [MSR blog](https://www.microsoft.com/en-us/research/blog/flint-a-visualization-language-for-the-ai-era/).
- Paper: "Flint: A Semantics-Driven Data Visualization Intermediate Language" by Yunhai Wang, Kecheng Lu, Junhao Chen, Alper Sarikaya and Chenglong Wang. arXiv 2607.20775, v1 submitted 2026-07-22, filed under cs.HC and cs.PL — [arXiv](https://arxiv.org/abs/2607.20775).
- Relationship to Data Formulator:
  - Data Formulator's `package.json` depends on `"flint-chart": ">=0.5.0"` and still lists `vega-lite` 6.4.1, `echarts` and `react-vega`. Its README says "They're built on Flint", and its v0.7 entry (2026-05-28) says "semantic chart engine powered by Flint" — [Data Formulator package.json](https://raw.githubusercontent.com/microsoft/data-formulator/main/package.json), [Data Formulator README](https://github.com/microsoft/data-formulator).
  - Flint's own code says that some designs were ported from Data Formulator, for example `vegalite/templates/map-style.ts`: "Data Formulator's map styles (`src/maps/styles.ts`)". Verified in code — [repo](https://github.com/microsoft/flint-chart/tree/main/packages/flint-js/src/vegalite/templates).
  - The README's hosted MCP endpoint is `https://flint.data-formulator.ai/mcp` — [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md).
- A Python port is in `packages/flint-py` (`pyproject` version 0.1.0, "Python port ... Vega-Lite backend", classifier "Development Status :: 4 - Beta"). The README says "its package is not yet released", and `https://pypi.org/pypi/flint-chart/json` returned 404 on 2026-12-20 — [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md).

### Inferences
- Flint is effectively the extracted, generalized chart engine of Data Formulator. Both come from the same team, centered on Chenglong Wang. Adopting Flint does not mean adopting Data Formulator.
- The project is about 7 months public and about 2 months past 1.0. It is young, though moving fast.

### Gaps
- I could not use the GitHub repo-level API, so the official contributor count and the full issue/PR history could not be retrieved directly (see section 7).

## 2. Architecture: the IL, the compiler pipeline and the backends

### Takeaway
Flint is a TypeScript compiler. Its input is a JSON intermediate language, `ChartAssemblyInput`, made of five parts: data, per-field semantic types, a library-agnostic `chart_spec`, and optional `theme_spec` and `interaction_spec`. It compiles in three stages (semantic frontend, then layout optimizer, then per-backend code generator) into native Vega-Lite, ECharts, Chart.js or Plotly specs, or into Excel chart artifacts. Flint does not draw pixels itself: it emits native specs and mounts the existing libraries.

### Cited Findings
- The IL type is `ChartAssemblyInput` in `packages/flint-js/src/core/types.ts`. Verified in code:
  - `data: {values: any[]} | {url: string}`
  - `semantic_types?: Record<string, string | SemanticAnnotation>`
  - `chart_spec: { chartType, title?, subtitle?, label?, source?, chrome?, encodings, ... }`
  - The `data.url` doc comment says "The MCP renderer reads local JSON/CSV/TSV files referenced by path; it does not fetch remote URLs."
  - [types.ts](https://github.com/microsoft/flint-chart/blob/main/packages/flint-js/src/core/types.ts)
- Example spec from the README — [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md):
  ```tsx
  const spec: ChartAssemblyInput = {
    data: { values: [ { Month: '2026-01', Users: 1200 }, { Month: '2026-02', Users: 1800 } ] },
    semantic_types: { Month: 'YearMonth', Users: 'Quantity' },
    chart_spec: { chartType: 'Line Chart', encodings: { x: 'Month', y: 'Users' } },
    theme_spec: 'economist',
    interaction_spec: { interactions: [{ type: 'inspect-index' }] },
  };
  <FlintChart spec={spec} />
  ```
- Pipeline, from `docs/architecture.md` (whose layout matches the files in `src/core`) — [architecture.md](https://github.com/microsoft/flint-chart/blob/main/docs/architecture.md):
  - **Stage 1, compiler frontend:** `resolveChannelSemantics()`, `computeZeroDecision()`, `declareLayoutMode()` and `convertTemporalData()`. It produces a backend-agnostic IR, `ChannelSemantics`. Semantic types are tiered (T0 to T1 to T2), so coarse labels degrade gracefully.
  - **Stage 2, optimizer:** `computeChannelBudgets()`, `filterOverflow()` and `computeLayout()`. Discrete axes use an "elastic budget"; continuous axes use a "gas-pressure stretch". There is also an aspect-ratio guard (within 1.15x) and facet-grid and radial models.
  - **Stage 3, code generator:** `build*Encodings()`, `template.instantiate()`, `restructureFacets()` and `applyLayoutToSpec()`. It outputs a native spec plus `_warnings`.
  - "Canonical orchestration: `packages/flint-js/src/vegalite/assemble.ts`."
- "Named views" are pivots computed over the IR, not by the LLM: transpose, permute, shift and transition (chart-type swap). The host stores only a state id in `chart_spec.chartProperties.pivot` — [architecture.md](https://github.com/microsoft/flint-chart/blob/main/docs/architecture.md).
- `src/core` holds about 80 modules, for example `layout-search.ts`, `legend-plan.ts`, `text-width.ts` (with a pre-generated `text-widths.generated.ts`), `semantic-types.ts`, `type-registry.ts` and `filter-overflow.ts`. There are backend folders `vegalite/`, `echarts/`, `chartjs/`, `plotly/`, `excel/` and `image-charts/`, plus `interactive/`, `react/`, `render/`, `validate/` and `geo/`. Verified in code (directory listing).
- Size (verified with `wc -l`): about 153k lines of TypeScript in `packages/flint-js/src`, and about 50.6k lines across 188 test files containing about 2,817 `it(`/`test(` cases.
- Package exports of `flint-chart` 1.2.2 (verified in `packages/flint-js/package.json`):
  - Subpaths: `./core`, `./vegalite`, `./echarts`, `./plotly`, `./chartjs`, `./excel`, `./image-charts`, `./validate`, `./interactive` (plus a per-backend `./interactive/*`), `./render`, `./geo`, `./react` (plus a per-backend `./react/*`), `./test-data` and `./gallery`.
  - ESM and CJS builds via tsup, `.d.ts` types, and `"sideEffects": false`.
- Runtime dependencies of `flint-chart` (verified in `package.json`): `@floating-ui/dom`, `chart.js ^4`, `d3-geo`, `d3-time`, `d3-time-format`, `echarts ^6.1`, `plotly.js-dist-min ^2.35`, `vega ^6.2`, `vega-lite ^5 || ^6` and `vega-tooltip`. React (>=18) is an optional peer dependency. Node >=18.
- `flint-chart-mcp` 1.2.2 adds `@modelcontextprotocol/sdk`, `@modelcontextprotocol/ext-apps`, `@napi-rs/canvas`, `@resvg/resvg-js`, `vega-interpreter` and `zod`, used for server-side PNG/SVG rendering. Verified in `packages/flint-mcp/package.json`.
- The paper describes Flint as producing "library-agnostic visualization configurations" and translating them into "complete, executable specifications for several targets: Vega-Lite, Apache ECharts, and Chart.js". Plotly and Excel came later, according to the README — [arXiv](https://arxiv.org/abs/2607.20775), [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md).

### Inferences
- All five rendering backends are hard dependencies, not optional peers. Installing `flint-chart` pulls in Vega, ECharts, Chart.js and Plotly. Subpath imports plus `sideEffects:false` should let a bundler keep only one backend, but I did not measure that.
- The npm tarball for 1.2.2 has an unpacked size of 68.6 MB in 658 files (npm registry `dist`). It ships `src/` and geo TopoJSON files, so install size is large, even if the browser bundle need not be.
- The output is a native spec (for example Vega-Lite JSON), so Flint can be used purely as a server-side or edge compiler that emits Vega-Lite or ECharts JSON for an existing renderer. This lowers lock-in.

### Gaps
- I found no measured browser bundle size per backend: I did not build the package, and the repo publishes no size budget.

## 3. Problems claimed solved and the evidence for them

### Takeaway
Flint claims short specs plus semantic types give better charts than LLM-written Vega-Lite, and that charts can be re-edited without another LLM call. The only quantitative evidence is one LLM-judged study by the authors, and it shows a modest edge. It is not an independent benchmark.

### Cited Findings
- Claims made in the blog:
  - Short default-reliant specs "often produce uninspiring charts".
  - Polished specs are long and brittle.
  - LLMs make errors on low-level details.
  - Default-guessing can be misleading.
  - [MSR blog](https://www.microsoft.com/en-us/research/blog/flint-a-visualization-language-for-the-ai-era/)
- In `packages/flint-js/src/README.md`, the library claims that when a user swaps fields, changes chart type or adds facets, "the compiler re-derives all parameters automatically — no LLM call needed". It describes a workflow of "LLM generates: chart type + semantic types (~10-line JSON)" — [flint-js src README](https://github.com/microsoft/flint-chart/blob/main/packages/flint-js/src/README.md).
- Paper evaluation, from §5.2 — [arXiv HTML](https://arxiv.org/html/2607.20775v1):
  - Setup: a Flint agent (Vega-Lite backend) against "DirectVL" (the LLM writes Vega-Lite), on 315 questions over TidyTuesday 2025 (63 tables, median 952 rows), graded by a GPT-5.1 vision grader on 4 criteria scored 0 to 5 each (out of 20).
  - Wins, ties and losses:
    - GPT-5.1: Flint 129 / tie 65 / VL 118 (p=0.05)
    - GPT-5-mini: 140 / 65 / 106 (p=0.001)
    - GPT-4.1: 135 / 70 / 106 (p=0.004)
  - The rows sum to 312 or 311, not 315; the paper does not explain the shortfall.
  - The advantage "grows as model capability decreases". Ties or DirectVL wins happen on simple charts such as single-series bars.
- Mean judge scores as reported in the blog (Flint vs DirectVL): GPT-5.1 16.27 vs 15.91; GPT-5-mini 16.16 vs 15.60; GPT-4.1 15.91 vs 15.34 — [MSR blog](https://www.microsoft.com/en-us/research/blog/flint-a-visualization-language-for-the-ai-era/).
- The §5.1 case study claims specs are "on average 85% shorter than native backend code". It is qualitative, uses synthetic gaming-market data and involved no user study — [arXiv HTML](https://arxiv.org/html/2607.20775v1).
- The paper's stated limitations — [arXiv HTML](https://arxiv.org/html/2607.20775v1):
  - In the paper version (July 2026), Flint supported only static specifications; brushing, zooming and cross-filtering were not first-class. The 1.0 release of 2026-10-19 later added interactions.
  - It assumes a one-to-one mapping from field to semantic type, which may not suffice for ambiguous fields.

### Inferences
- The quality gain is real but small: about 0.4 to 0.6 points out of 20, judged by an LLM from the same model family, on authors' own benchmark. The stronger, more defensible benefits are engineering ones: much shorter LLM output (fewer tokens and fewer schema errors), deterministic re-layout on field or chart-type changes without an LLM call, and consistent theming. Those are design properties, not measured outcomes.
- There is no human user study, no error-rate or render-failure-rate comparison and no independent replication.

### Gaps
- I did not read Appendix E, which holds the per-example analyses and full LLM results (past the fetched text). I found no third-party benchmark.

## 4. Features: implemented, documented only, or roadmap

### Takeaway
The feature surface in code is broad: about 51 chart types, 45 semantic types, 14 or more themes, 23 interaction presets, boards (dashboards) in the MCP layer, and SVG/PNG export. Interactivity and accessibility, however, are mainly Vega-Lite-only, and ECharts theming lags.

### Cited Findings
- **Chart types (implemented).** The README claims "52 chart types across 5 rendering backends". In code, I count 51 unique `chart:` names across the template folders. Vega-Lite has 39: Area, Bar, Bar Table, Boxplot, Bullet, Bump, Calendar Heatmap, Candlestick, Choropleth, Connected Scatter, Density, Donut, ECDF, Gantt, Grouped Bar, Heatmap, Histogram, KPI Card, Line, Lollipop, Map, Marginal, Pie, Pyramid, Radar, Range Area, Ranged Dot, Regression, Ridgeline, Rose, Scatter, Slope, Sparkline, Stacked Bar, Streamgraph, Strip, Table, Violin and Waterfall. Twelve types exist only on other backends (ECharts, Chart.js or Plotly): Bubble, Combo, Density Contour, Doughnut, Funnel, Gauge, Network Graph, Parallel Coordinates, Sankey, Sunburst, Tree and Treemap. Per-backend template counts: ECharts 37, Chart.js 22, Plotly 38. Verified in code with grep over `*/templates` — [repo](https://github.com/microsoft/flint-chart/tree/main/packages/flint-js/src).
- **Semantic types (implemented).** There are 45 entries in `SemanticTypes` in `core/semantic-types.ts`, for example Quantity, YearMonth, Rank, Country, City, Status, Boolean, Range, Number, IndexNumber and Unknown. Per-type behaviour (zero baseline, format, color scheme) comes from `core/type-registry.ts`. There is also an inline `SemanticAnnotation` (`intrinsicDomain`, `unit`, `sortOrder`), and a doc on adding a semantic type (`docs/adding-a-semantic-type.md`). Verified in code.
- **Automatic layout (implemented).** `core/compute-layout.ts`, `layout-search.ts`, `canvas-fit.ts` and `filter-overflow.ts` handle it. In 1.2.2:
  - The overflow policy reports `overflow` and `color-folded` warnings with `total`, `shown` and `needed` sizes, so the host can resize or scroll.
  - Small multiples draw up to 36 panels; past that the chart says "N more panels not shown".
  - [CHANGELOG](https://raw.githubusercontent.com/microsoft/flint-chart/main/CHANGELOG.md)
- **Themes (implemented).** Preset files in `core/theme/presets/`: apple, bbc, cartoon, datawrapper, de-stijl, economist, material, mckinsey, nature, nyt, pop, powerbi, powerbi-light and swiss (14, plus `icons.ts`). Themes can be extended, for example `{ extends: 'economist', id: 'our-brand', ... }` — [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md). Gap: the open issue #132 asks to "Apply theme_spec to ECharts backend (theme realization like Vega-Lite and Plotly)", so ECharts theming is incomplete — [issues](https://github.com/microsoft/flint-chart/issues/132).
- **Interactions (implemented since 1.0, 2026-10-19).**
  - `src/interactive/presets/` contains 23 presets: accessible-navigation, angular-brush, axis-highlight, brush, brush-zoom, click-annotate, click-group-highlight, click-highlight, context-activate, drag-reorder, hover-group-highlight, inspect, inspect-index, lasso-select, legend-dim, legend-toggle, linked-brush, long-press, navigate, ranged-dot-target, select and semantic-cohort, plus utils. User gestures become "semantic events" that an app can answer with `ChartUpdate`s — [interaction-capability-roadmap.md](https://github.com/microsoft/flint-chart/blob/main/docs/interaction-capability-roadmap.md).
  - The roadmap doc says "Flint focuses on interactions inside a chart. Opening application panels, navigating pages, fetching data, and changing business data remain application responsibilities."
  - Limitation: the accessible-navigation design doc says the preset "works on the Vega-Lite backend. Plotly, ECharts, and Chart.js have no interaction runtime yet" — [design-accessible-navigation.md](https://github.com/microsoft/flint-chart/blob/main/docs/design-accessible-navigation.md). That said, `interactive/echarts.ts`, `chartjs.ts` and `plotly.ts` exist as entry points. How complete they are relative to Vega-Lite is unclear from the code I read.
- **Dashboards or multi-view (implemented in the MCP layer).**
  - `packages/flint-mcp/src/board.ts` and `board-layout.ts`, plus the MCP tool `validate_board` and the agent skill `flint-board-author` ("one board spec whose headline, chart choice, layout and connected fields are decided"). Verified in code.
  - In `flint-js`, linked charts exist (`interactive/link.ts`, the `linked-brush` preset and `docs/design-linked-charts.md`).
- **Named views / pivots (implemented).** Flip, swap, series routing and chart-type transitions, computed by the compiler (`core/pivot.ts`, `chart-transitions.ts`) — [architecture.md](https://github.com/microsoft/flint-chart/blob/main/docs/architecture.md).
- **Export (implemented).**
  - `flint-chart/render` exports `renderSvg(input)` (Vega `view.toSVG()`). Verified in `packages/flint-js/src/render/index.ts`.
  - The MCP `render_chart` tool returns PNG or SVG through `@resvg/resvg-js` and `@napi-rs/canvas`. `docs/render-performance.md` says "Chart.js SVG is reported as an explicit skip because that renderer has no SVG engine."
  - Excel output comes through `assembleExcel`, and there is an Image-Charts hosted-URL backend (`src/image-charts`).
- **Maps (implemented in 1.1, 2026-11-15).** Maps, choropleths, globes and routes, with bundled TopoJSON in `src/geo` (world-110m, states-10m, counties, World Bank) — [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md).
- **Extensibility (documented and implemented).** There are guides `docs/adding-a-chart-template.md`, `adding-a-backend.md` and `adding-a-semantic-type.md`, plus `community-backends.md`. Open issues ask for more backends: Highcharts (#141), AntV (#158), CanvasXpress (#182) and @tanstack/charts (#133) — [issues](https://github.com/microsoft/flint-chart/issues).
- **Data transformation is out of scope.** The authoring skill says "Transform data before Flint. If the requested chart needs aggregation, filtering, joins, pivots, derived columns... use a coding, notebook, SQL, or data tool first." Some aggregation still happens in the compiler (`core/aggregate.ts`; open issue #187 says it counts missing values as 0 rather than skipping them like Vega) — [SKILL.md](https://github.com/microsoft/flint-chart/blob/main/agent-skills/flint-chart-author/SKILL.md), [issue #187](https://github.com/microsoft/flint-chart/issues/187).

### Inferences
- For a chat UI, the most mature path is the Vega-Lite backend: it has the most templates, full theming, the interaction runtime and accessibility. The other backends are partial.

### Gaps
- I did not check per-backend interaction parity (ECharts, Chart.js, Plotly) feature by feature.

## 5. How an LLM produces Flint specs: prompts, schemas, validation, repair

### Takeaway
Flint gives LLMs three things: agent "skills", which are markdown prompts; an MCP server with zod-typed tools; and a never-throwing `validateChart()` that returns errors and warnings for a repair loop. There is no built-in automatic repair loop; the host or agent re-prompts.

### Cited Findings
- Agent skills in `agent-skills/` (prompt documents in SKILL.md format): `flint-chart-author`, `flint-interaction-author`, `flint-board-author`, `flint-theme-author` and `flint-app-author`. The chart skill tells the model: "You write the input spec, not the output spec", "Reference columns by name", and not to re-serialize large datasets by hand — [agent-skills](https://github.com/microsoft/flint-chart/tree/main/agent-skills).
- MCP tools registered in `packages/flint-mcp/src/server.ts` (verified in code): `render_chart`, `compile_chart`, `validate_chart`, `list_chart_types`, `list_interaction_presets`, `get_flint_skill`, `list_themes` and `validate_board`. The server also registers resources and prompts. The input schemas are zod (`tools/schemas.ts`).
- Validation API (`flint-chart/validate`, verified in code):
  - `validateChart(input, backend)` never throws and returns `{ valid, warnings, errors, computedSize }`.
  - `validateChartInput()` throws on the first problem.
  - `validateSemanticTypes(types)` reports labels that are not registered.
  - Defaults are `DEFAULT_MAX_DATA_ROWS = 100_000` and `DEFAULT_MAX_CANVAS_DIM = 4000`.
- The board skill says `show({board})` "checks it and returns any fixes before drawing" — [flint-board-author SKILL.md](https://github.com/microsoft/flint-chart/blob/main/agent-skills/flint-board-author/SKILL.md).
- Known validator gap: open issue #68, "validate_chart silently accepts nonexistent chartProperties and options keys" (2026-07-21) — [issue #68](https://github.com/microsoft/flint-chart/issues/68).
- When a semantic type is unknown, the compiler falls back to the generic `Value` type (paper Appendix B), and fields with no annotation go through `inferVisCategory()` from the raw data (types.ts doc comment) — [arXiv HTML](https://arxiv.org/html/2607.20775v1).

### Inferences
- For Neuron, the natural design is an LLM tool call that emits `chart_spec` plus `semantic_types` with column names only. The server attaches rows that the Data Gateway returned, then runs `validateChart`, then does one repair re-prompt on errors. This mirrors the gateway's existing "repair once" pattern. The flint-mcp server is Node, while Neuron's backend is Python, and the Python port is unreleased.

### Gaps
- I did not find a published JSON Schema file for `ChartAssemblyInput` meant for structured-output and function-calling APIs. The zod schemas exist inside the MCP server, but I did not confirm a JSON Schema export.

## 6. Security, accessibility and performance

### Takeaway
There are no `eval` or `new Function` calls in the `flint-js` source, and there is a CSP-safe path for Vega. HTML/SVG is still injected through `innerHTML` in a few places, and an escaping gap is open. Accessibility exists but only for Vega-Lite. Large data is handled by truncating and warning, not by aggregating, and there are no published performance numbers.

### Cited Findings
- `grep` for `eval(` and `new Function` in `packages/flint-js/src` found no matches. Verified in code.
- Vega itself compiles expressions with `Function` by default. Flint supports an `expressionInterpreter` option ("For hosts whose CSP forbids eval: a Vega expression interpreter such as `vega-interpreter`'s", `react/chart.ts:109`) and parses with `{ast: true}` (`vegalite/interactive.ts:621`). Verified in code.
- `innerHTML` appears 4 times (verified in code):
  - `vegalite/canvas-furniture.ts:207` and `vegalite/interactive.ts:251` use SVG markup built with an `escapeAttr()` helper.
  - The tooltip at `vegalite/interactive.ts:128` uses vega-tooltip's `formatTooltip` with its `sanitize` option.
  - `overlay-icon-button.ts:32` uses an internal icon.
- Open issue #129 (2026-09-20): "Escape coverage gap: theme furniture geometry and the ECharts background option reach the SVG output unescaped" — [issue #129](https://github.com/microsoft/flint-chart/issues/129).
- The changelog describes 1.2.1 (2026-12-06) as "A security and maintenance release" — [CHANGELOG](https://raw.githubusercontent.com/microsoft/flint-chart/main/CHANGELOG.md). CI includes `codeql.yml`, and the repo has a Microsoft SECURITY.md. Verified in the clone's `.github/`.
- The MCP renderer reads local JSON/CSV/TSV files by path and "does not fetch remote URLs" (types.ts comment). The hosted MCP endpoint `flint.data-formulator.ai/mcp` would receive chart data, which matters for data privacy. Using the npm library or a self-hosted MCP server keeps data local — [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md).
- Accessibility:
  - The `accessible-navigation` preset gives a keyboard and screen-reader walk. It uses `role="application"` and a `role="status"` live region (`accessible-navigation/controller.ts`), and the chart is "one tab stop". It is Vega-Lite only — [design-accessible-navigation.md](https://github.com/microsoft/flint-chart/blob/main/docs/design-accessible-navigation.md).
  - It is opt-in (an interaction preset), not on by default.
  - Open issue #48 is titled "accessibility" (2026-07-09) — [issue #48](https://github.com/microsoft/flint-chart/issues/48).
- Performance:
  - `docs/render-performance.md` provides an opt-in benchmark runner that "makes no performance threshold or speedup claim" and does not run in CI.
  - Open issues #160 and #165 track compiler and preview performance work.
  - Large data: `validateChart` defaults to at most 100,000 rows. The optimizer truncates what cannot fit and reports `overflow` warnings.
  - [render-performance.md](https://github.com/microsoft/flint-chart/blob/main/docs/render-performance.md), [CHANGELOG](https://raw.githubusercontent.com/microsoft/flint-chart/main/CHANGELOG.md)

### Inferences
- In a chat UI that renders LLM-authored specs, the controls are: render with the CSP interpreter, escape model-written titles and sources (watch issue #129), keep data local (no hosted MCP), and aggregate in SQL before charting. All row data is serialized into the spec and the browser.

### Gaps
- There is no published browser rendering benchmark for large datasets, and no WCAG conformance statement.

## 7. Production readiness and community

### Takeaway
Flint is credible but young. It has an MIT licence, Microsoft ownership, a large test suite, typed ESM/CJS packages, React components, CI on Node 20 and 22, and roughly monthly minor releases. But development is dominated by one researcher, breaking changes still land in patch releases, and the Python package is unreleased.

### Cited Findings
- Licence: MIT, © Microsoft Corporation — [LICENSE](https://github.com/microsoft/flint-chart/blob/main/LICENSE).
- Popularity: 4,650 stars (GitHub search API, 2026-12-20). For comparison, Data Formulator has 17,781 — [repo](https://github.com/microsoft/flint-chart).
- Contributors, from `git log` author names in the clone (29 distinct names, including bots and duplicate identities): Chenglong Wang 586 commits plus "Chenglong-MS" 11, xavier-shaw 145, Copilot 98, Anon-link 43, then single digits. Verified in the clone.
- Commit cadence: 230 commits from 2026-09-20 to 11-20 and 54 since 2026-11-20 (from `git log`).
- Issues and PRs (GitHub search API, 2026-12-20): 25 open issues, 24 closed issues and 143 PRs. Open issues include #202 (number format), #198 (default design without a theme), #136 (ECharts facet headers offset), #102 ("Use camelCase instead of kebab_case in spec for consistency"), #80 ("Golden fixtures in shared/test-data no longer match the JS reference (705/705)", about the Python port), #67 (no control over axis label font size) and #65/#66 (Waterfall leaks the internal `__wf_lead` field into the axis title) — [issues](https://github.com/microsoft/flint-chart/issues).
- Stability: the 1.2.2 patch release includes "**Breaking (interactions):** A reported mark (`element.value`) names what it shows, where it used to carry the renderer's column names" — [CHANGELOG](https://raw.githubusercontent.com/microsoft/flint-chart/main/CHANGELOG.md).
- Tests: about 2,817 vitest cases across 188 files in flint-js. CI (`ci.yml`) runs `npm run test` on Node 20 and 22. No coverage reporting was found in the workflows. Verified in the clone.
- TypeScript: the package is written in TS and ships `.d.ts` for every subpath. React: the `flint-chart/react` `<FlintChart>` component has per-backend variants, with React >=18 as an optional peer. Verified in `package.json`.
- Docs: a project site with a gallery, live editor, Theme Lab and Chinese docs (`docs/zh-CN`); there are Discord and WeChat communities — [README](https://raw.githubusercontent.com/microsoft/flint-chart/main/README.md).
- Python: `flint-py` 0.1.0 is source only, not on PyPI, and covers only the Vega-Lite backend (verified in `pyproject.toml`, plus the PyPI 404).

### Inferences
- The bus factor is close to 1 (about 60% of commits come from one person, more counting the alias). This is a research-team project, not a Microsoft product with an SLA. The mitigating factor is that Flint emits standard Vega-Lite or ECharts JSON, so a Neuron integration could freeze or fork the compiler and keep rendering with mainstream libraries.
- Neuron's backend is Python (FastAPI/LangGraph). A Python-side compile is not production-ready today, so compilation would have to run in the frontend (TS) or in a Node sidecar.

### Gaps
- I could not get the official GitHub contributor count, issue response times or release notes beyond the changelog, because the repo-level API was blocked. I found no information on whether any Microsoft product other than Data Formulator (for example Copilot or Power BI) ships Flint. The blog names only Data Formulator and the MCP server.
