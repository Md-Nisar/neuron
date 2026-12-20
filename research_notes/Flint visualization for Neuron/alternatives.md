# Charting libraries and grammars as the renderer for LLM-generated charts in a React chat app (as of 2026-12-20)

Method note: versions, release dates and licences come from the npm registry API (registry.npmjs.org, queried 2026-12-20) and the PyPI JSON API. Bundlephobia's API did not answer from this environment, so bundle sizes were **measured by me**: the published minified browser build was downloaded from jsDelivr and compressed with `gzip -9`. These are full-bundle sizes. Tree-shaken ESM imports can be much smaller (ECharts and Chart.js especially). The GitHub API was not reachable from this session, so star counts and maintainer counts are missing (see Gaps).

## 1. Licence, current version, maintenance health

### Takeaway
Every candidate except Highcharts is under a permissive open-source licence (Apache-2.0, BSD-3, MIT or ISC). Highcharts needs a paid commercial licence for any company or SaaS use. Most libraries shipped releases in late 2026. The exceptions are Nivo (last release May 2025), the npm `@superset-ui/core` package (Dec 2024) and LIDA (Feb 2024), which look stale.

### Cited Findings
Data in this table comes from the [npm registry](https://registry.npmjs.org/) and [PyPI](https://pypi.org/), queried 2026-12-20.

| Package | Latest version | Release date | Licence |
|---|---|---|---|
| echarts | 6.1.0 | 2026-05-19 | Apache-2.0 |
| echarts-for-react | 3.1.0 | 2026-11-17 | MIT |
| vega-lite | 6.5.0 | 2026-10-08 | BSD-3-Clause |
| vega | 6.4.3 | 2026-12-16 | BSD-3-Clause |
| vega-embed | 8.0.0 | 2026-12-20 | BSD-3-Clause |
| vega-interpreter | 2.3.3 | 2026-12-16 | BSD-3-Clause |
| react-vega | 8.0.0 | 2025-08-27 | no licence field in package metadata (Vega org repo is BSD-3) |
| plotly.js-dist-min | 4.3.1 | 2026-11-27 | MIT |
| react-plotly.js | 4.1.0 | 2026-07-29 | MIT |
| chart.js | 4.6.3 | 2026-12-06 | MIT |
| react-chartjs-2 | 6.0.2 | 2026-12-19 | MIT |
| @observablehq/plot | 0.6.19 | 2026-11-05 | ISC (still pre-1.0) |
| highcharts | 13.1.1 | 2026-09-20 | proprietary (`https://www.highcharts.com/license`) |
| highcharts-react-official | 3.2.4 | 2026-12-08 | MIT wrapper |
| recharts | 3.11.3 | 2026-11-29 | MIT |
| @nivo/core | 0.99.0 | 2025-05-23 | MIT |
| @antv/g2 | 5.4.9 | 2026-12-01 | MIT |
| @antv/gpt-vis | 1.6.0 | 2026-12-15 | MIT |
| @superset-ui/core (npm) | 0.20.4 | 2024-12-10 | Apache-2.0 |
| vl-convert-python | 1.9.0.post1 | 2026-01-21 | (PyPI) |
| lida (PyPI) | 0.0.14 | 2024-02-06 | (PyPI) |

- **Highcharts licensing:**
  - The free licence covers personal and educational use only. The EULA calls it "a license for non-commercial use only." — [Highcharts Shop](https://shop.highcharts.com/); [EULA](https://shop.highcharts.com/license-eula)
  - Any company project, client work or internal operations needs a commercial licence. — [Highcharts for Education](https://www.highcharts.com/education/)
  - Showing charts to users outside the company needs a SaaS or SaaS+ licence. Pricing depends on scope and on whether the licence is perpetual or annual. Resellers list Core internal licences as "call for price." — [Highcharts channel FAQ](https://shop.highcharts.com/channel-partner-faq); [ComponentSource](https://www.componentsource.com/license/highcharts)
- **react-vega** is still a live repo in the `vega` GitHub org. It describes itself as "a lightweight React wrapper around vega-embed" and exposes `<VegaEmbed>` and `useVegaEmbed`. v8 removed the `data`, `width`, `height` and `signalListeners` props: data and signal updates now go through the View API. — [vega/react-vega](https://github.com/vega/react-vega)
- **LIDA:** the repo shows about 3.3k stars and 79 open issues, but no listed releases. — [microsoft/lida](https://github.com/microsoft/lida)

### Inferences
- Rule out Highcharts for Neuron on cost and licensing grounds unless the company already holds a SaaS licence. It is the only option here that cannot be used commercially for free.
- Avoid Nivo and LIDA as dependencies. Their last releases date from 2025 and 2024 respectively.
- `@superset-ui/core` on npm has not moved since Dec 2024. The Superset plugin layer now lives inside the Superset monorepo and is not a practical standalone renderer.
- Vega's tight December 2026 cadence (vega 6.4.3, vega-embed 8.0.0, vega-interpreter 2.3.3) shows active maintenance by the UW IDL / Vega org.
- Apache ECharts has foundation backing (Apache Software Foundation). Its 6.x line is current: 6.1.0 came out in May 2026, and no 6.1.x patch had been released by December.

### Gaps
- GitHub stars, contributor counts and the number of active maintainers could not be retrieved, because the GitHub API was blocked in this session.
- I found no current public list price for Highcharts SaaS licences.

## 2. Bundle size (min + gzip)

### Takeaway
For full browser builds: Chart.js (~73 KB gz), Observable Plot (~67 KB gz plus d3) and Highcharts (~99 KB gz) are the smallest. A complete Vega-Lite stack is about 276 KB gz. Full ECharts is about 359 KB gz, but its tree-shaken "simple" build is about 164 KB gz. Plotly is by far the heaviest: about 1.4 MB gz for the full build and about 390 KB gz for the basic build. GPT-Vis is about 704 KB gz.

### Cited Findings
Sizes were measured by me on 2026-12-20 from the jsDelivr builds: [jsDelivr](https://cdn.jsdelivr.net/npm/), compressed with gzip -9.

| Build | Minified | Gzipped |
|---|---|---|
| echarts 6.1.0 `dist/echarts.min.js` (all charts) | 1,095 KB | 359 KB |
| echarts 6.1.0 `dist/echarts.simple.min.js` (line/bar/pie subset) | 488 KB | 164 KB |
| vega 6.4.3 `build/vega.min.js` | 509 KB | 175 KB |
| vega-lite 6.5.0 `build/vega-lite.min.js` | 251 KB | 79 KB |
| vega-embed 8.0.0 `build/vega-embed.min.js` | 65 KB | 22 KB |
| vega-interpreter 2.3.3 | 5 KB | 2 KB |
| **Vega + Vega-Lite + vega-embed total** | ~825 KB | **~276 KB** |
| plotly.js-dist-min 4.3.1 | 4,708 KB | 1,445 KB |
| plotly.js-basic-dist-min 4.3.1 | 1,165 KB | 390 KB |
| chart.js 4.6.3 `chart.umd.min.js` | 217 KB | 73 KB |
| @observablehq/plot 0.6.19 UMD (excludes d3) | 206 KB | 67 KB |
| d3 v7 (peer dependency of Plot) | 274 KB | 89 KB |
| highcharts 13.1.1 core | 273 KB | 99 KB |
| recharts 3.11.3 UMD (appears unminified; ESM use with React shared will be smaller) | 671 KB | 177 KB |
| @antv/g2 5.4.9 | 1,063 KB | 322 KB |
| @antv/gpt-vis 1.6.0 UMD (bundles G2, G6, T8 and more) | 2,425 KB | 704 KB |

### Inferences
- Observable Plot needs d3, so a Plot stack costs about 156 KB gz in total.
- Measured on the same basis, the Vega-Lite stack (about 276 KB gz) is lighter than full ECharts (about 359 KB gz). ECharts wins if you register only the chart types you need through its modular `echarts/core` import.
- Any of these can be lazy-loaded with `React.lazy` on the first chart message, so the main chat bundle does not have to pay the cost.

### Gaps
- Bundlephobia numbers were not available. Tree-shaken ESM sizes for each library were not measured.

## 3. Declarative JSON, schema validation and spec surface

### Takeaway
Only Vega-Lite and Vega have an official, published JSON Schema, and they are fully declarative JSON with no functions. ECharts options are JSON-serialisable unless you use function callbacks (formatters), but ECharts ships no official JSON Schema. Plotly figures are JSON (`data` + `layout`) and have a machine-readable "plot-schema". Chart.js, Highcharts and GPT-Vis are JSON-like configs that accept callbacks. Recharts and Nivo are React component trees, so they are not a serialisable spec format. Observable Plot is a JavaScript API, not JSON.

### Cited Findings
- VegaChat (JetBrains, January 2026) chose Vega-Lite because "code generation introduces security risks and complicates interactive modification." It validates generated specs against the Vega-Lite v5 JSON schema, uses heuristics to catch empty charts, and runs a repair loop of up to five LLM attempts. — [VegaChat, arXiv 2601.15385](https://arxiv.org/html/2601.15385v1)
- GPT-Vis accepts charts as JSON objects or as a "declarative markdown-like syntax that LLMs can generate without learning complex APIs." It embeds charts as `vis` code fences in Markdown and lists 27 chart types: 19 statistical, 6 relationship and 2 text. — [antvis/GPT-Vis](https://github.com/antvis/GPT-Vis)
- In ECharts, most non-function inputs are "treated as data only." Callback inputs such as `label.formatter` are JavaScript functions. — [ECharts security guide](https://echarts.apache.org/handbook/en/best-practices/security)
- Flint is a semantics-driven intermediate language. Authors declare what fields mean, and a compiler emits Vega-Lite, Apache ECharts or Chart.js. It was submitted on 22 July 2026 by Yunhai Wang, Kecheng Lu, Junhao Chen, Alper Sarikaya and Chenglong Wang. — [Flint, arXiv 2607.20775](https://arxiv.org/abs/2607.20775)

### Inferences
- **Spec surface (my estimate, not measured):**
  - The Vega-Lite and ECharts option surfaces each run to hundreds of properties.
  - A Neuron-owned constrained spec can stay small: chart type from an enum of about 8, x/y/series/facet field references, aggregate, sort, limit, title, units, and the format chosen from an enum. That is a few dozen properties, and Pydantic or JSON Schema can validate it on the server.
  - A small spec also suits the project's existing Pydantic `AgentAnswer` structured-output pattern.
- **Hybrid pattern:** the LLM emits a constrained JSON spec, and the server validates it with Pydantic. The server binds data from the Data Gateway result, not from LLM-written values. A compiler then produces Vega-Lite, or ECharts options with no functions. This is structurally the same idea as Flint, and it works with any renderer.

### Gaps
- No official ECharts option JSON Schema was found. Community TypeScript types (`EChartsOption`) exist, but I did not verify them in this session.

## 4. How well LLMs generate each format (benchmarks)

### Takeaway
No benchmark found in this research compares Vega-Lite and ECharts head to head.
- **Python code:** VisEval (Microsoft, 2024) tested only Matplotlib and Seaborn. GPT-4 reached a 75% pass rate with Matplotlib, and validity collapsed with the less common Seaborn.
- **Vega-Lite:** studies report 79–87% accuracy with GPT-3.5/4-class models. JSON-format errors and transform or faceting misuse are the main failure modes. A schema-validate-and-repair loop drives render errors to about 0% (VegaChat).
- **Flint vs. direct Vega-Lite:** Flint's own evaluation shows a structured intermediate language beats direct Vega-Lite, and the margin widens as the model gets weaker.

### Cited Findings
- **VisEval** (Microsoft, arXiv 2407.00981): 2,524 queries over 146 databases. It scores validity, legality and readability, and only Matplotlib and Seaborn were evaluated. — [VisEval](https://arxiv.org/html/2407.00981v2)
  - GPT-4 on Matplotlib: 3.29% invalid, 21.44% illegal, 75.27% pass, quality 2.89.
  - GPT-4 on Seaborn: 25.41% invalid, 58.70% pass. The authors attribute the drop to less pre-training data.
  - GPT-3.5 on Matplotlib: 61.79% pass. CodeLlama-7B: 28.17% pass.
  - The paper says "no model achieved a higher quality score with Seaborn."
  - With GPT-3.5 on single-table Matplotlib: LIDA 67.77% pass, Chat2VIS 69.93%, CoML4VIS 67.55%.
- **Text2Vis / VisCoder2** characterise VisEval as Python-only, and list nvBench (Luo et al., 2021) as the Vega-Lite benchmark. — [VisCoder2, arXiv 2510.23642](https://arxiv.org/pdf/2510.23642); [Text2Vis](https://arxiv.org/html/2507.19969v1)
- **Vega-Lite generation on nvBench** (arXiv 2401.11255): GPT-3.5 "performed strongly" on nvBench. The main errors were JSON format mistakes and misuse of Vega-Lite transformations. — [Visualization Generation with LLMs: An Evaluation](https://arxiv.org/html/2401.11255v2)
- **arXiv 2408.13391**: a GPT-4 prompt reached 87.02% accuracy on 740 queries drawn from three datasets, not nvBench. The paper cites about 79% on nvBench for an earlier LLM system, but its accuracy definitions differ. Its failures were malformed JSON, or valid JSON with incorrect Vega-Lite syntax. — [arXiv 2408.13391](https://arxiv.org/html/2408.13391)
- **VegaChat** (GPT-4o-mini plus a schema-validation repair loop):
  - VegaChat scored a 0.0% visualization error rate and a 0.3% empty-chart rate on NLV. LIDA/Altair scored 30.6% and 35.1%.
  - VegaChat's Spec/Vision scores were 83.9 / 85.1, against 50.4 / 65.8 for LIDA.
  - Its failure modes were hallucinated Vega-Lite fields, weak transform and facet use, and schema-valid but empty charts (for example, filtering on "JP" when the data says "Japan").
  - Source: [VegaChat](https://arxiv.org/html/2601.15385v1)
- **Flint LLM study** (TidyTuesday 2025, 63 tables, 315 questions, GPT-5.1 used as a VLM grader on the VisEval protocol, Vega-Lite backend only). Pairwise results, Flint wins / ties / DirectVL wins:
  - GPT-5.1: 41% / 21% / 38% (p = 0.05).
  - GPT-5-mini: 45% / 21% / 34% (p = 0.001).
  - GPT-4.1: 43% / 23% / 34% (p = 0.004).
  - Ties and DirectVL wins mostly came on simple charts.
  - The paper did not report invalid-spec rates or LLM token counts. The "85% shorter" figure is from a hand-written case study.
  - The win/tie/loss rows sum to 311–312, not 315.
  - Source: [Flint, arXiv 2607.20775](https://arxiv.org/html/2607.20775)

### Inferences
- Frontier models can already write Vega-Lite reliably for simple charts. Most of the reliability comes from schema validation plus a repair loop, not from the format itself.
- A constrained intermediate spec (Flint, or a Neuron-owned DSL) mainly helps on complex charts and with cheaper models. That matters if Neuron uses small or free-tier models.
- No study evaluates direct LLM generation of ECharts options. ECharts' strength for LLMs is anecdotal: its prevalence in Chinese web data and its adoption by Wren AI (section 9).

### Gaps
- The MatPlotAgent benchmark and Chart-to-code (ChartMimic / Plot2Code) were not fetched in this session. Both are Python/matplotlib-oriented, so they are less relevant to choosing a JSON renderer.
- I found no 2024–2026 paper that directly compares Vega-Lite and ECharts JSON generation accuracy with the same model.

## 5. Security: does rendering a spec run code?

### Takeaway
- **Vega/Vega-Lite:** the default build compiles expressions with the `Function` constructor, which needs CSP `unsafe-eval`. Pairing vega-interpreter with `ast: true` removes that requirement, at about a 10% performance cost.
- **ECharts:** pure JSON options run no code, but several string fields are dangerous: HTML tooltip formatters, link URLs, `extraCssText` and regex strings. ECharts says it "cannot properly sanitize untrusted inputs," and a tooltip XSS (CVE-2026-45249) was fixed only in 6.1.0.
- **Plotly:** Plotly's own policy says it targets trusted data. Highcharts likewise renders HTML in labels.

### Cited Findings
- **Vega:**
  - The runtime "uses the Function constructor to create JavaScript functions from the generated code," which conflicts with a CSP that lacks `unsafe-eval`.
  - Since Vega 5.13, `vega-interpreter` evaluates the expression AST directly. To use it, call `vega.parse(spec, null, { ast: true })` and then `new View(runtime, { expr: expressionInterpreter })`.
  - The cost is that parse and dataflow run "on average ~10% slower," and "interactive updates may incur higher penalties."
  - The interpreter is opt-in.
  - Source: [Vega CSP / interpreter docs](https://vega.github.io/vega/usage/interpreter/)
- **ECharts:**
  - "ECharts itself cannot properly sanitize untrusted inputs." `tooltip.formatter` (as an HTML string or DOM) and `toolbox.dataView.optionToContent` render HTML directly.
  - Raw URLs in `title.link`, `title.sublink` and treemap/sunburst `data.link` accept `javascript:` and `data:` URLs.
  - `tooltip.extraCssText` accepts CSS, and `saveAsImage.name` is not validated.
  - The `dataset.transform` filter `config.reg` regex has no complexity limits, which creates a ReDoS risk.
  - String-template formatters and `renderMode: 'richText'` are "internally implemented and safe from injection."
  - The guide advises escaping with `echarts.format.encodeHTML`, sanitising on the server, and using a sandboxed iframe for untrusted code.
  - Source: [ECharts security guide](https://echarts.apache.org/handbook/en/best-practices/security)
- **CVE-2026-45249:** in the ECharts Lines series, the default tooltip wrote `series.data[i].name` into innerHTML without escaping. It was fixed in 6.1.0. — [Apache ECharts advisories](https://security.apache.org/projects/echarts/); [Snyk](https://security.snyk.io/vuln/SNYK-JS-ECHARTS-16874133)
- **Plotly:**
  - Plotly's security policy says the typical use case is "visualizing data from trusted sources." Earlier 1.x versions tried to guard against XSS, but "issues may still exist."
  - Past advisories covered SVG XSS (fixed in 1.16.0) and prototype pollution (fixed in 2.25.2).
  - Sources: [plotly.js SECURITY.md](https://unpkg.com/plotly.js@4.1.1/SECURITY.md); [Plotly advisory 2016](https://plotly.com/chart-studio-help/security-advisories/2016-08-08-plotlyjs-xss-advisory/); [GitLab advisory DB](https://advisories.gitlab.com/pkg/npm/plotly.js/)
- **Highcharts:** titles, series names and axis labels can carry HTML such as `<a href='javascript:...'>` and must be filtered when the source is untrusted. — [Highcharts security docs](https://highcharts.com/docs/chart-concepts/security)
- **LIDA:** "generates and executes code" and warns users to "run LIDA in a secure environment." — [microsoft/lida](https://github.com/microsoft/lida)

### Inferences
- For Neuron, the safe pattern is:
  1. Never let the LLM supply functions, HTML, URLs, CSS or regex.
  2. Compile from a Neuron-owned spec on the server into a function-free renderer config.
  3. Use ECharts' `richText` tooltips, or escape every data string.
  4. For Vega, either strip `expr`, `signal` and `calculate`/`filter` expression strings from LLM-written specs, or allow them only under vega-interpreter with a strict CSP.
- Vega expressions are a sandboxed expression language, not arbitrary JavaScript: the parser blocks access to globals, per the docs' mention of the parser's own security checks. Under the default build, though, they still compile through `Function`.
- Python-code approaches (LIDA, Chat2VIS, Vanna) are a poor fit for Neuron's rule of "no eval/shell-executing tools" (CLAUDE.md security model).

### Gaps
- I did not confirm whether current plotly.js 4.x strips `javascript:` hrefs in `<a>` tags inside text, labels or hovertemplate.
- I did not confirm whether vega-embed 8 exposes the `ast`/`expr` options directly. The Vega docs page only shows `vega.parse` and `View`.

## 6. Interactivity

### Takeaway
ECharts has the richest interactivity out of the box from JSON alone: tooltip, `dataZoom` (slider and inside), brush, legend toggling, `toolbox`, drill-down through treemap/sunburst, and linked charts via `echarts.connect`. Vega-Lite has a principled declarative selection grammar (point and interval selections, bind to legend or scales for zoom/pan, cross-filtering through params), but these must be authored in the spec. Plotly has built-in zoom, pan, box/lasso select and a modebar. Chart.js needs plugins for zoom. Observable Plot is mostly static, with tooltip/pointer marks.

### Cited Findings
- ECharts SSR mode turns off animation and event modules. Version 5.5.0 added a lightweight client runtime for limited interaction on SSR SVG. — [ECharts SSR handbook](https://echarts.apache.org/handbook/en/how-to/cross-platform/server); [ECharts 5.5.0 features](https://echarts.apache.org/handbook/en/basics/release-note/5-5-0)
- VegaChat highlights that declarative Vega-Lite specs "can be validated and modified safely," which enables UI wizards that adjust axes, aggregation or transforms after generation. — [VegaChat](https://arxiv.org/html/2601.15385v1)

### Inferences
- These capability descriptions come from my general knowledge of the libraries' documentation and were not re-fetched this session. Treat them as needing confirmation: Vega-Lite selection params (`point`, `interval`, `bind: "scales"`), ECharts `dataZoom`, `brush`, `connect`, Plotly `dragmode` (select/lasso), and the chartjs-plugin-zoom plugin.
- For conversational refinement ("zoom into Q3", "only show EMEA"), the most robust approach is to have the agent edit the small Neuron spec and re-render, rather than relying on client-side selection state.

### Gaps
- I did not fetch the interactivity docs for each library, so no per-feature citation is available.

## 7. Performance with large data

### Takeaway
ECharts (Canvas by default, with optional SVG, progressive rendering and a `large` mode for scatter and lines) and Plotly (WebGL traces such as `scattergl`) handle the largest point counts. Vega renders to Canvas or SVG with a JavaScript dataflow, and is comfortable in the low tens of thousands of points. Chart.js uses Canvas only. SVG-only libraries (Recharts, Nivo-SVG, Observable Plot) degrade beyond a few thousand marks.

### Cited Findings
- ECharts documents choosing Canvas or SVG per scenario. — [ECharts: Render with SVG or Canvas](https://echarts.apache.org/handbook/en/best-practices/canvas-vs-svg/)
- The Flint study's datasets had a median of 952 rows, but the median aggregated output was 37 rows. — [Flint](https://arxiv.org/html/2607.20775)

### Inferences
- In a chat UI fed by SQL aggregates, most charts are under 1,000 rows (the Flint data supports this), so renderer performance is rarely the bottleneck. Cap rows on the server (for example 5,000) and aggregate there.
- The point-count thresholds above are estimates from general knowledge, not measured benchmarks.

### Gaps
- No authoritative cross-library rendering benchmark was retrieved.

## 8. Accessibility, theming, export, server-side rendering

### Takeaway
- **ECharts:** has an explicit `aria` component that generates descriptions and decal patterns for colour-blind users. It must be imported manually in modular builds.
- **Vega:** emits ARIA attributes on SVG output (`aria`/`description` properties, Vega 5.11+). This comes from my general knowledge and was not re-verified this session.
- **Highcharts:** has the most mature accessibility module, but it is commercial.
- **Server-side rendering:** both ECharts and Vega support it. ECharts has a zero-dependency string SVG SSR (5.3+). Vega uses vl-convert, a Rust/Deno-based converter (PyPI 1.9.0.post1, January 2026) that produces SVG, PNG and PDF from Vega-Lite without a browser.

### Cited Findings
- ECharts accessibility:
  - The AriaComponent must be imported manually since ECharts 5.
  - `aria.enabled: true` plus `aria.decal.show: true` applies default decal patterns, and `aria.decal.decals` customises them.
  - Sources: [ECharts Web Accessibility](https://echarts.apache.org/handbook/en/best-practices/aria); [ECharts SSR](https://echarts.apache.org/handbook/en/how-to/cross-platform/server)
- ECharts SSR: `echarts.init(null, null, { renderer: 'svg', ssr: true, width, height })` produces an SVG string. It was introduced in 5.3.0 as a "zero-dependency" solution, and the current server code needs version 5.5.0 or later. — [ECharts SSR handbook](https://echarts.apache.org/handbook/en/how-to/cross-platform/server)
- vl-convert-python 1.9.0.post1 was released on 2026-01-21. — [PyPI](https://pypi.org/project/vl-convert-python/)

### Inferences
- **Server-side export for Neuron's Python backend:** vl-convert-python is a pip install that converts Vega-Lite to PNG or SVG on the server. That fits a Python FastAPI stack better than running Node for ECharts SSR, and is useful for email or Slack exports and for VLM-based eval grading.
- **Dark mode:**
  - ECharts has built-in `dark` themes and `registerTheme`.
  - Vega-Lite uses `config` objects, with vega-themes such as `dark`.
  - Both can be driven from CSS variables. This is general knowledge and was not re-fetched.

### Gaps
- No official description was found of what ARIA output ECharts produces in SVG SSR mode.
- Vega's ARIA and keyboard support was not re-verified this session.

## 9. Renderer choices in comparable open-source NL-to-chart systems

### Takeaway
The field splits two ways: declarative specs (Vega-Lite, and now ECharts) for production chat and BI products, and executed Python code for research prototypes.
- **Python code:** LIDA and Chat2VIS run Matplotlib-style code.
- **Vega-Lite:** used by Data Formulator, VegaChat, and Wren AI's legacy v1 path.
- **ECharts:** Wren AI switched new projects to ECharts (v2 "recommended" endpoint).
- **Own DSL:** GPT-Vis uses its own JSON/markdown DSL on AntV G2.
- **Multiple backends:** Flint compiles to Vega-Lite, ECharts or Chart.js.

### Cited Findings
- **LIDA:** generates and executes visualization code for libraries such as matplotlib, seaborn, altair and d3, and warns to run it in a secure environment. — [microsoft/lida](https://github.com/microsoft/lida)
- **Wren AI:** "New projects (classic and agentic) render charts as Apache ECharts via `/v2/generate_chart`". Pre-existing projects "continue to use Vega-Lite via the legacy `/v1/generate_vega_chart`." The v2 endpoint is marked "Recommended." No switch date is given. — [Wren AI chart generation API](https://wrenai.readme.io/reference/cloud_chart_generation)
- **GPT-Vis:**
  - It uses JSON or a markdown-like DSL in `vis` fences, and supports streaming partial input ("charts can appear before the response is complete").
  - It has an MCP server (`antvis/mcp-server-chart`), is MIT-licensed, and offers Vue, vanilla and shadcn React components.
  - Source: [antvis/GPT-Vis](https://github.com/antvis/GPT-Vis)
- **Chat2VIS** generates visualization code directly from natural language. On VisEval it was evaluated with Matplotlib and Seaborn (69.93% / 65.30% pass with GPT-3.5). — [VisEval](https://arxiv.org/html/2407.00981v2); [Chat2VIS paper](https://arxiv.org/pdf/2302.02094.pdf)
- **VegaChat (JetBrains):** generates Vega-Lite rather than code, for security and editability. — [VegaChat](https://arxiv.org/html/2601.15385v1)
- **Flint** (co-authored by Chenglong Wang, who also leads Data Formulator) targets Vega-Lite, ECharts and Chart.js. — [Flint](https://arxiv.org/abs/2607.20775)

### Inferences
- Wren AI moving from Vega-Lite to ECharts is the most relevant industry signal for a production text-to-SQL chat product. Likely reasons are ECharts' default look, interactivity and chart breadth (my inference, not stated by Wren). Flint offering both backends hedges the same choice.
- **Recommendation implied by the evidence:** a hybrid. The LLM emits a small Neuron-owned JSON spec (or Flint IL). The server validates it with Pydantic or JSON Schema and binds the Data Gateway rows. A compiler targets ECharts (primary chat renderer, function-free options, `richText` tooltips, ECharts 6.1.0 or later) and/or Vega-Lite (vl-convert for server-side PNG and SVG export and evaluation). This keeps the model away from HTML and functions and lets the renderer change later.

### Gaps
- **Vanna AI:** I could not verify its renderer in this session. From general knowledge, it asks the LLM for Plotly Python code and executes it, which would need confirmation.
- **Data Formulator:** I did not verify its current renderer here (Vega-Lite historically, possibly Flint now). It is covered by another researcher.
- **Superset plugin layer:** the `@superset-ui/*` npm packages last published in December 2024. Superset's chart plugins are tied to its form-data and backend query model, so they are not a standalone LLM renderer. This is my assessment and was not cited.
