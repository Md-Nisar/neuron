# Microsoft Data Formulator: architecture, relationship to Flint, and reusable parts

Research date: 2026-12-20. Code facts come from a read-only shallow clone of `microsoft/data-formulator`, default branch `main`, HEAD `5477f0e` ("[deploy] Merge pull request #411 from microsoft/dev", committed 2026-08-15, release 0.8.0b1). None of the code was installed or run. "Verified in code" means I read it in that clone. "Paper/README claim" means I did not check it against code.

Repo URL used for code citations: https://github.com/microsoft/data-formulator (paths are relative to the repo root at commit 5477f0e).

## Architecture: frontend, backend, agents, data engines, LLM providers, and NL/UI to transform to chart

### Takeaway
Data Formulator (DF) is a monolithic single-page app plus server. The frontend is React 18, MUI 7, Redux Toolkit and Vite. The backend is a Python/Flask server, `data_formulator` on PyPI, that bundles the built frontend. A tool-calling "AnalystAgent" (via LiteLLM) writes **Python (pandas/DuckDB) transformation code**. The server runs that code in a sandbox, and the agent also emits a compact chart spec `{chart_type, encodings, config}` plus per-field semantic types. **Flint (`flint-chart` npm) compiles that spec to Vega-Lite**, and vega-embed renders it. Each derived table keeps its code, its parent tables and the triggering prompt, which forms the "data thread" history.

### Cited findings (verified in code)
- **Frontend dependencies** (`package.json`): `react ^18.2.0`, `@mui/material ^7.1.1`, `@reduxjs/toolkit`, `redux-persist`, `react-dnd` (drag-and-drop encoding shelf), `@tiptap/*` (report editor), `vega ^6.2.0`, `vega-lite 6.4.1`, `vega-embed`, `react-vega`, **`flint-chart >=0.5.0`**, plus `echarts ^6.0.0`, `chart.js ^4.5.1`, `d3`, `@azure/msal-browser` and `oidc-client-ts`. The build uses Vite 7 and the tests use Vitest. The frontend `package.json` is `"private": true`, version 0.1.0, so it is not published to npm. — [package.json](https://github.com/microsoft/data-formulator/blob/main/package.json)
- **Rendering path in DF is Vega-Lite only.** `src/app/utils.tsx` imports `assembleVegaLite` from `flint-chart`. `VisualizationView.tsx` and `EncodingShelfCard.tsx` call vega-embed `embed(...)` with `renderer: 'canvas'`. I found no `src/` file that imports ECharts or Chart.js directly. `vite.config.ts` lists them only in `dedupe` as "Flint's (optional) peer deps". — [src/app/utils.tsx](https://github.com/microsoft/data-formulator/blob/main/src/app/utils.tsx), [vite.config.ts](https://github.com/microsoft/data-formulator/blob/main/vite.config.ts)
- **Backend** (`pyproject.toml`): package `data_formulator` version `0.8.0b1`, `requires-python >=3.11`, licence MIT, description "Data Formulator is a research prototype for data visualization powered by AI.", classifier "Development Status :: 4 - Beta". Dependencies include `flask`, `flask-cors`, `flask-limiter`, `flask-session`, `openai`, `litellm>=1.84.0,<1.92`, `duckdb`, `pandas`, `pyarrow`, `scikit-learn`, `vl-convert-python` (server-side Vega-Lite rendering), `PyJWT[crypto]`, and about 12 database/cloud connectors (pymongo, azure-cosmos, azure-kusto, pymysql, clickhouse, mssql-python, psycopg2, boto3/athena, BigQuery, databricks-sql-connector). The entry points are `data_formulator` (the Flask app) and `data_formulator_desktop` (pywebview). — [pyproject.toml](https://github.com/microsoft/data-formulator/blob/main/pyproject.toml)
- **LLM providers**: `model_registry.py` defines `BUILTIN_PROVIDERS = {'openai', 'azure', 'anthropic', 'gemini', 'ollama'}` plus "arbitrary custom providers (e.g. DEEPSEEK, QWEN)" configured by environment variables. Azure can use `azure_identity` when no key is set. All calls go through `litellm.completion(...)` in `agents/client_utils.py`. — [py-src/data_formulator/model_registry.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/model_registry.py), [agents/client_utils.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/agents/client_utils.py)
- **Agent architecture (0.8)**: `analyst/agent.py` describes a single "AnalystAgent", "the unified data analyst agent shell", that replaces the earlier separate `DataAgent` and `ReportGenAgent`. It is "a vanilla tool-calling loop, plus the skills layer":
  - Inspection tools: `execute_python_script` and `inspect_source_data`.
  - Committing actions: `visualize` and `delegate`.
  - Gated actions unlocked by `load_skill`, for example `write_report`.
  - Skills are folders with `SKILL.md` and `tools.json` (`analyst/skills/core`, `report`, `data-loading`).
  - The run ends when the model commits no action. — [py-src/data_formulator/analyst/agent.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/analyst/agent.py)
- **The `visualize` tool contract** (`analyst/skills/core/tools.json`) takes:
  - `title`, `subtitle`, `display_instruction` and `input_tables`;
  - `code`: "Python code producing a DataFrame assigned to output_variable";
  - `chart`: "Chart spec: {chart_type, encodings:{x,y,...}, config:{}}";
  - `field_metadata`: "Map of field name -> Semantic…" annotations.

  `SKILL.md` constrains `chart_type` to a reference table and includes a semantic-type reference. For example, "Regression" draws its trend line automatically, configured with `{"regressionMethod": ...}`. — [analyst/skills/core/tools.json](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/analyst/skills/core/tools.json), [SKILL.md](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/analyst/skills/core/SKILL.md)
- **Other agents** (`agents/`):
  - `agent_chart_restyle.py`: a style-refinement agent, served at the `/chart-restyle` route.
  - `agent_data_loading_chat.py`: 2,377 lines.
  - `agent_simple.py`: single-call agents, such as NL-to-filter producing a "structured JSON query specification (Selection…)".
  - `agent_sort_data.py`, `agent_starter_questions.py`, `agent_code_explanation.py`, `agent_workflow_distill.py` and `semantic_types.py`.

  Flask routes in `routes/agents.py` include `/analyst-streaming`, `/refresh-derived-data`, `/nl-to-filter`, `/classify-chart-intent`, `/chart-restyle`, `/code-expl` and `/data-loading-chat`. — [py-src/data_formulator/routes/agents.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/routes/agents.py)
- **Data engine**: workspace tables are stored as Parquet (`datalake/workspace.py`, `parquet_utils.py`; with local, ephemeral or Azure Blob workspace back ends). `agents/agent_utils_sql.py::create_duckdb_conn_with_parquet_views` opens an in-memory DuckDB with one view per Parquet table. The sandbox worker pre-imports pandas, numpy, duckdb, pyarrow, scipy and sklearn, so generated code can use pandas or DuckDB SQL inside Python. — [agents/agent_utils_sql.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/agents/agent_utils_sql.py), [sandbox/local_sandbox.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/sandbox/local_sandbox.py)
- **Python-side chart semantics**: `workflows/chart_semantics.py` says it is "intentionally minimal. The flint-chart TS library is the canonical source of truth for formatting, color schemes, tick constraints…". Its type registry "mirrors type-registry.ts". `workflows/create_vl_plots.py` (2,017 lines) assembles Vega-Lite in Python for server-side use. — [workflows/chart_semantics.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/workflows/chart_semantics.py)
- **Data threads / provenance**: the `DictTable` type has `derive?: { source: string[], code: string, codeSignature?: string, dialog: any[], trigger: Trigger, ... }`. The `Chart` type is `{ id, chartType, encodingMap, tableRef, source: "user"|"trigger", config, title, subtitle, themeId /* Flint theme preset id */, styleVariants, ... }`. The UI is `src/views/DataThread.tsx` (3,404 lines) and `EncodingShelfCard.tsx` (1,178 lines, the concept encoding shelf). — [src/components/ComponentType.tsx](https://github.com/microsoft/data-formulator/blob/main/src/components/ComponentType.tsx)
- **README (0.8.0b1, 2026-08-15)**: "One unified flow: load data, ask questions, review results, and branch in the Data Thread"; more data sources including Databricks; "Better charts: explore more Flint-powered charts, recommendations, themes, and styling tools." — [README.md](https://github.com/microsoft/data-formulator/blob/main/README.md)

### Inferences
- In DF, the LLM decides chart type, encodings, field semantic types and transformation code. Flint then deterministically fills in sizing, formatting, colour and similar details. This division of labour is the main pattern worth copying.
- DF's core design differs from Neuron's in one important way: DF has the LLM write arbitrary Python and executes it server-side. Neuron's Data Gateway runs validated SQL only. A Neuron design should take DF's chart-spec half and leave out the code-execution half.

### Gaps
- I did not trace the frontend agent-to-chart wiring line by line (for example, how `chart.encodings` maps to `encodingMap` in `dfSlice.tsx`). I only confirmed that `vlAdaptChart`, `vlRecommendEncodings` and `assembleVegaLite` are imported from `flint-chart` there.
- The `design-docs/35-…` and `36-…` files cited in `agent.py` were not in the clone's `docs/` folder, so I could not read them.

## Papers backing Data Formulator and their evaluations

### Takeaway
There are two peer-reviewed HCI/VIS papers. Both evaluations are small qualitative lab studies with 10 and 8 participants. Neither reports quantitative accuracy or benchmark results. The 0.7 and 0.8 agent and Flint architecture is newer than both papers and has no published evaluation in DF's own materials.

### Cited findings (paper claims)
- **DF1**: "Data Formulator: AI-powered Concept-driven Visualization Authoring", by C. Wang, J. Thompson and B. Lee (arXiv 2309.10094, Sep 2023). It introduces "concept binding": users define data concepts in natural language or by example, bind them to visual channels, and an AI agent transforms the data. The evaluation was a user study with 10 participants, with qualitative findings only. — [arXiv 2309.10094](https://arxiv.org/abs/2309.10094)
- DF1 was presented at IEEE VIS 2023, and MSR says it received a Best Paper Honorable Mention. I could not confirm the journal (TVCG) version. — [MSR publication page](https://www.microsoft.com/en-us/research/publication/data-formulator-ai-powered-concept-driven-visualization-authoring/), [MSR blog](https://www.microsoft.com/en-us/research/blog/data-formulator-a-concept-driven-ai-powered-approach-to-data-visualization/)
- **DF2**: "Data Formulator 2: Iterative Creation of Data Visualizations, with AI Transforming Data Along the Way", by C. Wang, B. Lee, S. Drucker, D. Marshall and J. Gao (arXiv 2408.16119, Aug 2024, revised Feb 2025). MSR lists it as a CHI 2025 paper. It combines GUI and natural-language input, lets the AI generate the transformation code, and organises iteration history as "data threads" for reuse and branching. The evaluation was a user study with 8 participants, who "develop their own iteration styles". — [arXiv 2408.16119](https://arxiv.org/abs/2408.16119), [MSR publication page](https://www.microsoft.com/en-us/research/publication/data-formulator-2-iteratively-creating-rich-visualizations-with-ai/)
- The README does not list paper citations. It links to an MSR blog post and a video. — [GitHub repo page](https://github.com/microsoft/data-formulator)

### Inferences
- Neither paper evaluates Flint or the semantic-type compiler. Any claim that Flint charts are better rests on Flint's own materials, not on the DF papers.

### Gaps
- I found no published quantitative evaluation of DF's chart quality or agent accuracy, such as nvBench-style accuracy.

## Relationship to Flint

### Takeaway
The connection is strong and verifiable. **Flint is the chart engine that was extracted from Data Formulator.** Until 2026-07-13, DF contained an in-tree library `src/lib/agents-chart/`, a semantic-type chart compiler with Vega-Lite, ECharts and Chart.js back ends. The "0.8 prep" commit deleted it and replaced it with the npm dependency `flint-chart`. DF is now Flint's main consumer and reference application. The two projects share the lead author and maintainer, Chenglong Wang.

### Cited findings (verified in code and git history)
- **The extraction commit**: `eaf9430`, "0.8 prep" (Chenglong Wang, 2026-07-13).
  - It deletes `src/lib/agents-chart/**`, including `core/semantic-types.ts` (978 lines), `core/compute-layout.ts` (1,627), `core/recommendation.ts` (1,200), `core/field-semantics.ts` (1,095), `core/decisions.ts`, `core/type-registry.ts`, `chartjs/templates/*` and `docs/README.md` (1,246).
  - It deletes `src/gallery/ChartGallery.tsx`.
  - In `package.json` it replaces `"gofish-graphics": "^0.0.22"` with `"flint-chart": "^0.2.1"`. — git history of [microsoft/data-formulator](https://github.com/microsoft/data-formulator)
- **The deleted `agents-chart/README.md`** describes what is now Flint's design: "A semantic-level visualization library that compiles data + semantic annotations into chart specifications for multiple rendering backends. The LLM outputs only chart type, field assignments, and a semantic type per field (e.g. Revenue, Rank, CategoryCode). A deterministic compiler derives all low-level parameters… Pure TypeScript · No UI framework dependencies · Data-in, spec-out". It also says "Because the output is native library code (Vega-Lite, ECharts, or Chart.js)…". — `git show eaf9430^:src/lib/agents-chart/README.md`
- **Current imports from `flint-chart`** in DF's `src/`:

  | File | Imports |
  |---|---|
  | `ChartTemplates.tsx` | template definitions |
  | `ComponentType.tsx` | `channels`, `ChartTemplateDef` |
  | `ChartVariantStrip.tsx` | `DEFAULT_THEME_ICON`, `THEME_PRESETS` |
  | `ChartQuickConfig.tsx` | `ChartEncoding`, `ChartOption`, `EncodingActionDef` |
  | `dfSlice.tsx` | `vlAdaptChart`, `vlRecommendEncodings` |
  | `chartRecommendation.ts` | `vlGetTemplateDef` |
  | `utils.tsx` | `assembleVegaLite` |

  — [src/](https://github.com/microsoft/data-formulator/tree/main/src)
- **DEVELOPMENT.md**: "DF depends on the published `flint-chart` package"; to co-develop against a local checkout, use `FLINT_CHART_LOCAL=../flint-chart/packages/flint-js/src yarn start`. — [DEVELOPMENT.md](https://github.com/microsoft/data-formulator/blob/main/DEVELOPMENT.md)
- **README mentions**:
  - "Love the charts? They're built on Flint… an open-source visualization language that compiles compact chart specs into polished visualizations."
  - The v0.7 (2026-05-28) entry: "refine 30+ chart types (semantic chart engine powered by Flint)".

  The v0.7 claim is retrospective. At 0.7 the engine was still the in-tree `agents-chart` library, before it was renamed or extracted. — [README.md](https://github.com/microsoft/data-formulator/blob/main/README.md)
- **The Flint repo** (`microsoft/flint-chart`, MIT) publishes the npm packages `flint-chart` and `flint-chart-mcp`. A Python port, `flint-py`, is in preview and not yet on PyPI. The repo claims "52 chart types across 5 backends: Vega-Lite, ECharts, Chart.js, Plotly, and native Excel charts". It had about 4.7k stars, and Flint 1.0 and 1.1 were announced on 2026-10-19 and 2026-11-15. The repo's only DF mention is the hosted MCP endpoint `flint.data-formulator.ai/mcp`. — [microsoft/flint-chart](https://github.com/microsoft/flint-chart) (GitHub page fetched 2026-12-20; the release dates and chart count are the repo's own claims, not checked in code)

### Inferences
- Flint is neither a replacement for DF nor merely used by it. It is DF's chart layer, spun out as a standalone library, so that agents and apps other than DF can use it. The hosted MCP server is on the data-formulator.ai domain.
- DF on `main` (0.8.0b1, August) pins `flint-chart >=0.5.0`, while Flint 1.x shipped in Oct–Nov 2026. DF's released code therefore uses a pre-1.0 Flint and exercises only the Vega-Lite back end. DF is not evidence that the ECharts, Chart.js, Plotly or Excel back ends are mature.
- Both projects share one primary maintainer, Chenglong Wang, who authored 836 of the commits in the 200-commit history window I fetched. That is a bus-factor risk for both projects.

### Gaps
- I could not read `microsoft/flint-chart`'s own git history to see whether it was seeded from DF's `agents-chart` history. GitHub API access was not enabled in this session, and I did not clone that repo.
- I did not verify which `flint-chart` version DF's `yarn.lock` resolves to.

## Reusable parts for a separate conversational AI product (Neuron)

### Takeaway
Only Flint is cleanly reusable as a library: it is an MIT npm package with no UI framework dependency. DF itself is MIT and on PyPI (`data_formulator`), but it ships as a whole application: the Flask app bundles a Vite build. Its agents, data threads and encoding shelf are tightly coupled to DF's Redux state, workspace and sandbox. They are reference designs to borrow ideas and prompts from (MIT allows copying with attribution), not importable components.

### Cited findings (verified in code)
- **Licence**: MIT (in `pyproject.toml` and `LICENSE`). — [pyproject.toml](https://github.com/microsoft/data-formulator/blob/main/pyproject.toml)
- **Packaging**: PyPI `data_formulator`, with entry points `data_formulator = data_formulator:run_app` and `data_formulator_desktop`. Vite builds the frontend into `py-src/data_formulator/dist` (`vite.config.ts` `outDir`). The npm `package.json` is `private: true`. — [vite.config.ts](https://github.com/microsoft/data-formulator/blob/main/vite.config.ts)
- **PyPI release history**: 0.5.0.1 (2025-11-07), 0.5.1 (2025-12-09), 0.6 (2026-01-27), 0.7.0a1 (2026-03-03), 0.7.0 (2026-05-28), 0.8.0a1–a4 (2026-07-14 to 07-23) and 0.8.0b1 (2026-08-15). The classifier is "4 - Beta". — [PyPI data-formulator](https://pypi.org/project/data-formulator/#history)
- **Candidate assessment**:

  | Candidate | Where | Reusable as-is? | Notes |
  |---|---|---|---|
  | Chart spec compiler (semantic types to Vega-Lite) | `flint-chart` npm | **Yes** (library) | The DF-proven API surface is `assembleVegaLite`, `vlRecommendEncodings`, `vlAdaptChart`, `vlGetTemplateDef`, `THEME_PRESETS` and `channels`. |
  | Agent `visualize` contract and chart-type/semantic-type prompt reference | `analyst/skills/core/tools.json`, `SKILL.md` | Copy and adapt (MIT) | A good template for a Neuron tool schema, but drop the `code` (Python) field. |
  | Python-side semantic resolution | `workflows/chart_semantics.py`, `create_vl_plots.py`, `agents/semantic_types.py` | Partly (pure Python modules) | Inside the `data_formulator` package, not a separate library. Pulls in a heavy dependency tree (about 12 database connectors). Flint calls the TS side "the canonical source of truth". |
  | Data-transformation agents | `analyst/agent.py` (2,156 lines), `agents/*` | No | Built around arbitrary Python execution, DF workspaces and LiteLLM. Conflicts with Neuron's SQL-only Data Gateway and its rule against eval tools. |
  | Chart recommendation | `src/app/chartRecommendation.ts` uses Flint's `vlRecommendEncodings`/`vlGetTemplateDef` | Via Flint | The recommendation logic itself now lives in Flint (formerly `agents-chart/core/recommendation.ts`, 1,200 lines). |
  | Chart restyle agent | `agents/agent_chart_restyle.py` (361 lines) | Pattern only | An LLM rewrites style config; it maps to "conversational chart refinement". |
  | Data thread UX | `src/views/DataThread.tsx` (3.4k lines) and Redux `DictTable.derive` | No (UI is coupled to MUI/Redux/DF state) | The data model (derived table: source tables, code, trigger prompt, chart list) is a useful design to copy into Neuron's thread/turn model. |
  | Concept encoding shelf (drag fields to channels) | `EncodingShelfCard.tsx`, `react-dnd` | No | Analyst-tool UX, probably too heavy for a chat interface. |

### Inferences
- For Neuron, the realistic reuse is: (a) `flint-chart` in the frontend, (b) the shape of DF's `visualize` tool and its semantic-type vocabulary in Neuron's structured output (`AgentAnswer`), with Neuron's Data Gateway rows replacing DF's Python code, and (c) DF's derive/trigger provenance model as inspiration for "refine this chart" turns.
- If Neuron wants server-side PNG/SVG export, DF uses `vl-convert-python` (from the Vega project, not Microsoft), which Neuron could use directly.

### Gaps
- I did not check whether `flint-chart` has transitive dependencies or a bundle size that would matter for Neuron's frontend. That belongs to the Flint-focused research.

## Security model

### Takeaway
**DF executes LLM-generated Python on the server.** That is the core of its `visualize` and `execute_python_script` tools. The default "local" sandbox is an in-process-family subprocess guarded by Python audit hooks. That is defence in depth, not a security boundary: CPython audit hooks are not designed to contain hostile code. The Docker sandbox is stronger but opt-in and lightly configured. Auth supports OIDC, Azure EasyAuth and GitHub OAuth, with an anonymous browser-UUID fallback. Nothing in DF's model matches Neuron's "no eval/shell tools; model-written SQL never reaches a database directly" rules.

### Cited findings (verified in code)
- **Sandbox selection**: the `--sandbox` CLI option or `SANDBOX` env var, `local` (default) or `docker` (`app.py` line 105 and argparse at line 455; `sandbox/__init__.py`).
  - `app.py` warns "SECURITY WARNING: Multi-user mode with no sandbox is dangerous… Set SANDBOX=docker or SANDBOX=local for production deployments".
  - There is a `NotASandbox` that runs `exec(code, namespace)` in the main process, documented as "for benchmarking only… NOT exposed as a CLI option". — [app.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/app.py), [sandbox/not_a_sandbox.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/sandbox/not_a_sandbox.py)
- **LocalSandbox** (`sandbox/local_sandbox.py`) is a persistent warm `multiprocessing` worker. It:
  - scrubs env vars matching KEY/SECRET/TOKEN/PASSWORD/CREDENTIAL/CONNECTION_STRING;
  - pre-imports numpy, pandas, duckdb, pyarrow, scipy and sklearn before installing `sys.addaudithook`;
  - blocks file writes, and reads outside the workspace or library directories;
  - blocks the events `subprocess`/`shutil`/`os.system|exec|spawn|fork|kill` and `socket.connect/bind/...`;
  - blocks `ctypes.dlopen`;
  - blocks imports of `subprocess`, `shutil`, `socket`, `http`, `urllib`, `requests`, `ctypes`, `multiprocessing`, `signal` and `resource`, except re-import of `ctypes` when it is already loaded.

  The code comment says the hooks block "file writes, network access, subprocess spawning, and dangerous imports". — [sandbox/local_sandbox.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/sandbox/local_sandbox.py)
- **DockerSandbox** runs `docker run --rm --memory 512m --cpus 1 --pids-limit 256 --user uid:gid`, mounts the workspace read-only and an outputs directory read-write. I saw no `--network none`, `--read-only` or `--cap-drop` flags in the assembled command. — [sandbox/docker_sandbox.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/sandbox/docker_sandbox.py)
- **Code signing**: the server HMAC-signs generated code after it runs successfully. `/refresh-derived-data` verifies the signature before it re-executes code sent back by the browser (`security/code_signing.py`). In dev mode the key is fixed and deterministic, "not secure for production". — [security/code_signing.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/security/code_signing.py)
- **Auth** (`auth/identity.py`): `AUTH_PROVIDER=oidc` gives `user:<sub>`; `azure_easyauth` gives `user:<principal>`; unset on localhost gives single-user `local:<os_username>`; unset on 0.0.0.0 gives "anonymous only", `browser:<uuid>` from the `X-Identity-Id` header. The providers are in `auth/providers/` (`oidc.py`, `azure_easyauth.py`, `github_oauth.py`). There is a server-side `token_store.py` and `flask-session` (SQLite). Other security modules are `security/url_allowlist.py`, `path_safety.py`, `log_sanitizer.py` and `sanitize.py`. — [auth/identity.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/auth/identity.py)
- **Data source access**: connectors (MySQL, Postgres, MSSQL, BigQuery, Databricks, Kusto and others) load data into the DF workspace as Parquet. Queries then run over that local copy, not under the caller's database role. — `pyproject.toml` connector dependencies and `datalake/`

### Inferences
- An anonymous deployment on 0.0.0.0 with the default local sandbox gives any visitor the ability to make the LLM run Python on the server, constrained only by audit hooks. Audit hooks are widely documented as bypassable, because they do not isolate memory or interpreter internals. Adopting DF's backend would breach Neuron's security model (ADR 0003, and Data Gateway ADR 0016). Neuron should take only the client-side chart compiler.
- DF's DockerSandbox does not set `--network none` in code, so network blocking in the docker mode depends on the image or host configuration. This is worth noting if anyone proposes running DF next to Neuron.

### Gaps
- I did not find a published DF threat model or pen-test. `SECURITY.md` is Microsoft's standard vulnerability-reporting boilerplate (not examined in detail).
- I did not verify whether `/analyst-streaming` is rate-limited. `flask-limiter` is wired to `demo_stream` in `app.py`, line 271.

## Maturity: releases, activity, contributors, stated intended use

### Takeaway
DF is very active and popular, but it remains a self-described "research prototype" at "Beta" status. It has a single dominant maintainer, rapid breaking re-architectures (0.5, then 0.7, then 0.8 replaced its agent model and chart engine within about 9 months), and the latest release is a pre-release (0.8.0b1).

### Cited findings
- On 2026-12-20 GitHub showed about 17.8k stars, 1.8k forks, 58 open issues, 69 open PRs and 1,435 commits on main. The latest stable release is 0.7 (2026-05-28); the latest preview is 0.8.0b1 (2026-08-15). — [GitHub repo page](https://github.com/microsoft/data-formulator)
- `pyproject.toml` says "Data Formulator is a research prototype for data visualization powered by AI", "Development Status :: 4 - Beta". — [pyproject.toml](https://github.com/microsoft/data-formulator/blob/main/pyproject.toml)
- **Author distribution** in the last 200 commits of the clone (verified with `git log`): Chenglong Wang 836, y-agent-ai 254, Dan Marshall 147, zhb-ai 67, dependabot 40, others in single or double digits. Counts are over the reachable history of the shallow clone, which includes merged branches. The 0.8 cycle includes commits with Chinese-language messages about desktop/Windows packaging, which points to outside contributors. — git history, [microsoft/data-formulator](https://github.com/microsoft/data-formulator)
- **Re-architecture evidence**:
  - The 0.8 `analyst/agent.py` "replaces the separate DataAgent… and ReportGenAgent".
  - Commit `229ad57`, "agent unification", was made on 2026-08-11.
  - The chart engine was swapped to Flint on 2026-07-13, and before that from `gofish-graphics`.
  - The commit messages in the 0.8 cycle are largely terse ("fix", "ok", "minor", "various updates").
- The tests directory has `backend/`, `frontend/` and `database-dockers/`, about 171 Python and `*.test.ts` files. — repo `tests/`

### Inferences
- DF is a fast-moving research codebase. Its APIs change without deprecation cycles, so Neuron should not depend on DF internals. Flint's 1.x versioning, if Flint follows semver, is the more appropriate dependency boundary.

### Gaps
- I could not get exact contributor or release counts from the GitHub API, because API access was not enabled in this session. The GitHub page did not display a contributor count.
- I did not find any statement of production use by Microsoft products or a support SLA.

## Known limitations and open issues

### Takeaway
Open issues cluster around four areas: local/Ollama model reliability, database connector failures, Docker build and deployment problems, and long-session context limits. That pattern fits a research prototype rather than hardened software.

### Cited findings
- The open issues include:
  - #547, "Input too long" interrupts the request in a long session;
  - #544, the title is drawn over the map in exported images;
  - #473, the MSSQL connector fails on `TIMESTAMP`/`ROWVERSION` columns;
  - #427, a request for semantic layer support via MCP;
  - #398, chart insight fails with `LLM_UNKNOWN_ERROR` when the model lacks image input;
  - #371, the Docker build fails (`canvas` native compile error and a Vite JS heap OOM);
  - #362, #336, #181 and #180, Ollama and small local models failing ("No code block found in the response");
  - #215, a request for multiple tables as source;
  - #193, a request for more chart types;
  - #186, deployment questions.

  — [GitHub issues](https://github.com/microsoft/data-formulator/issues) (fetched 2026-12-20)
- **Verified in code**: `MAX_DISPLAY_ROWS` defaults to 10,000 (`app.py`, line 109). The build script needs `NODE_OPTIONS=--max-old-space-size=8192` (`package.json` `build`). — [app.py](https://github.com/microsoft/data-formulator/blob/main/py-src/data_formulator/app.py), [package.json](https://github.com/microsoft/data-formulator/blob/main/package.json)
- **Verified in code**: LiteLLM is pinned `<1.92` because "litellm 1.92+ switched to a Rust/maturin build and ships manylinux-only wheels". — [pyproject.toml](https://github.com/microsoft/data-formulator/blob/main/pyproject.toml)

### Inferences
- The failures with small local models (#180, #181) suggest that DF's code-generation approach depends on strong frontier models. A constrained chart spec validated against Flint's chart-type list is more robust than free Python, which supports using only the spec half in Neuron.
- Chart-related issues (#544 export overlap, #193 chart types) are modest, which suggests the Vega-Lite path through Flint is the stable part.

### Gaps
- The issue list was read from the first page only (25 of 58 open issues). I did not review closed security issues or advisories.
