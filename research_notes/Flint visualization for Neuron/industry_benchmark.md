# Industry benchmark: how AI and analytics products present charts and insights in conversational interfaces

Research date: 2026-12-20. Every finding is dated where the source gives a date. Status labels: GA (generally available), Preview, Beta, Announced. "Inferred" means not stated by the vendor. Search budget was limited (~20 tool calls), so some products (Julius, Hex, Tableau rendering internals) are thinly covered; those gaps are listed explicitly.

## Q1. How are charts generated: declarative spec, model-written plotting code, or native BI visuals?

### Takeaway
The market splits into three clear camps. (1) General assistants (ChatGPT, Gemini in Sheets, Perplexity Labs, Claude's analysis tool) have the model write and run code (Python/matplotlib or JavaScript) and return an image or code-rendered component. (2) Cloud data-agent products built for embedding (Google Conversational Analytics API, Snowflake CoWork, formerly Snowflake Intelligence) have the model emit a **Vega-Lite JSON spec** that a client renders. (3) BI incumbents (Power BI, Fabric, Databricks Genie, Tableau, ThoughtSpot, Amazon Quick Suite, Excel) map the answer onto **their own native visual objects**, so the chart is immediately editable, pinnable and governed. Among the vendors building for third-party embedding, the declarative-spec approach is the clear direction.

### Profiles and cited findings

**ChatGPT (OpenAI): code execution, matplotlib, with an "interactive" re-rendering for some types**
- Data analysis writes and runs Python on uploaded data, using pandas for analysis and Matplotlib for charts — [OpenAI Help: Data analysis with ChatGPT](https://help.openai.com/en/articles/8437071-data-analysis-with-chatgpt)
- Interactive charts are supported for bar, line, pie and scatter; other types come back as static images. If a chart has a toggle, users can "Switch to interactive chart" and back; hovering shows values — [OpenAI Help](https://help.openai.com/en/articles/8437071-data-analysis-with-chatgpt)
- Interactive tables and charts with an expandable view were announced in May 2024 — [OpenAI: Improvements to data analysis in ChatGPT](https://openai.com/index/improvements-to-data-analysis-in-chatgpt)
- The sandbox cannot make external web requests or API calls — [OpenAI Help](https://help.openai.com/en/articles/8437071-data-analysis-with-chatgpt)
- Third-party (Coursera, March 2026): interactive bar/pie/scatter/line; non-interactive histograms, box plots, heatmaps, area, radar, treemap, bubble, waterfall — [Coursera](https://www.coursera.org/articles/chatgpt-code-interpreter) (secondary; OpenAI's list is authoritative)

**Claude (Anthropic): JavaScript analysis tool, React/HTML artifacts, and inline visuals (Beta)**
- Analysis tool: Claude writes and runs JavaScript in the app for real-time data analysis; a main use is analyzing and visualizing uploaded CSVs; file must fit in the context window — [Claude Support: analysis tool](https://support.claude.com/en/articles/10008684-enabling-and-using-the-analysis-tool)
- Inline interactive charts, diagrams and visualizations in responses announced 2026-03-12; Beta, on by default, all plans; extended to Claude Cowork on all paid plans 2026-04-22. Inline visuals are "temporary" and change as the conversation evolves; artifacts are the persistent, shareable, side-panel form — [Claude blog: Claude builds visuals](https://claude.com/blog/claude-builds-visuals); coverage [The Register, 2026-03-13](https://www.theregister.com/2026/03/13/claude_charts_a_new_course/)
- React artifacts reportedly have Recharts, d3, lodash, shadcn and Tailwind available — [skills.sh data-viz guide](https://skills.sh/altimateai/altimate-code/data-viz) (secondary; not confirmed in Anthropic docs, label as inferred)

**Microsoft Copilot in Excel: native Excel charts/PivotTables via Agent Mode**
- Agent Mode builds PivotTables, charts, slicers and financial models; GA on Windows January 2026, then web and Mac, for commercial M365 Copilot and Personal/Family/Premium; not yet in EU/UK for consumer plans — [Microsoft Support: Agent Mode in Excel](https://support.microsoft.com/office/agent-mode-in-excel-a2fd6fe4-97ac-416b-b89a-22f4d1357c7a); [Excel blog: GA on desktop](https://techcommunity.microsoft.com/blog/ExcelBlog/agent-mode-in-excel-is-now-generally-available-on-desktop/4457408)
- Older "App Skills" chart route being removed by late February 2026 (discontinued) — [Microsoft Support: Create charts with Copilot in Excel](https://support.microsoft.com/en-gb/topic/create-charts-with-copilot-in-excel-0c07842d-4492-4c2b-8c3a-fb3114653ad7)

**Power BI Copilot / Q&A: native Power BI visuals**
- Copilot creates and edits report pages from prompts and shows an outline of which fields it uses — [Microsoft Learn: Create reports with Copilot](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-create-reports)
- Copilot can write a DAX query that the user runs (F5) to see results — [Microsoft Learn: Copilot reports overview](https://learn.microsoft.com/power-bi/create-reports/copilot-reports-overview)
- **Q&A is being retired in December 2026**; Copilot is the replacement (discontinued) — [Microsoft Learn: Copilot reports overview](https://learn.microsoft.com/power-bi/create-reports/copilot-reports-overview)

**Microsoft Fabric data agent: "Fabric Visuals" native renderer, spec in run steps**
- Charts are rendered with **Fabric Visuals**, the same foundation used in Fabric apps; 9 types: line, multi-line, column, multi-column, stacked column, pie, scatter, area, stacked area. Hover tooltips. Colors, fonts, titles and labels are preset and **cannot be customized**. Page updated 2026-12-10 — [Microsoft Learn: data agent visuals](https://learn.microsoft.com/fabric/data-science/data-agent-visuals)
- **Max 200 rows charted**; above that the chart is silently truncated to the first 200 rows — [same](https://learn.microsoft.com/fabric/data-science/data-agent-visuals)
- Rendered visuals only work in the Fabric data agent UI, not SDK, M365 Copilot, Teams or Foundry; but **"the underlying visualization specification (chart type, axes, and aggregated data) is emitted in the assistant run's steps, so a client can reconstruct the chart"**; through M365 Copilot, code interpreter can be used instead — [same](https://learn.microsoft.com/fabric/data-science/data-agent-visuals)
- Agent generates read-only SQL, DAX or KQL; does not interpret trends or causes — [Microsoft Learn: data agent concept](https://learn.microsoft.com/fabric/data-science/concept-data-agent)

**Google Gemini in Sheets: Python code execution, static image**
- For complex requests Gemini translates the prompt to Python, runs it and analyzes the output; simpler questions use formulas (January 2025) — [Google Workspace Updates](https://workspaceupdates.googleblog.com/2025/01/generate-charts-and-insights-with-gemini-google-sheets.html)
- Generated charts are **static images**: not connected to source data, not editable after insertion; changes require regenerating — [Google Workspace Updates](https://workspaceupdates.googleblog.com/2025/01/generate-charts-and-insights-with-gemini-google-sheets.html)
- Most consistent on files under 1 million cells — [same](https://workspaceupdates.googleblog.com/2025/01/generate-charts-and-insights-with-gemini-google-sheets.html)

**Google Looker Conversational Analytics / Conversational Analytics API: Vega-Lite**
- The API returns charts as **Vega-Lite JSON**, or SVG images (Looker sources only, v1alpha/v1beta). A sub-agent **runs Python to produce the Vega-Lite JSON**. Official sample renders the spec with Altair — [Google Cloud: Render an agent response as a visualization](https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/render-visualization)
- Looker docs: "leverages Vega-lite for conversation chart generation"; line, area, bar fully supported; maps, heatmaps and tooltip charts supported "but possibly unpredictable"; types outside the Vega catalog unsupported; max 5,000 rows per query — [Looker docs: Converse with Looker data](https://docs.cloud.google.com/looker/docs/studio/conversational-analytics-looker)
- Conflict: the API docs list pie and scatter among supported types, Looker docs do not — compare the two pages above.

**Perplexity: code-generated assets (Labs) and inline finance charts (Computer)**
- Labs (launched May 2025) produces spreadsheets, charts, dashboards and simple web apps via code execution; runs ~10 minutes; outputs land in an Assets tab for download — [Perplexity: Introducing Labs](https://perplexity.ai/hub/blog/introducing-perplexity-labs); [TechCrunch 2025-05-29](https://techcrunch.com/2025/05/29/perplexitys-new-tool-can-generate-spreadsheets-dashboards-and-more/)
- Perplexity Computer renders inline financial charts using **TradingView Lightweight Charts** (candlesticks, volume, moving averages, zoom, pan) — [FX News Group](https://fxnewsgroup.com/forex-news/platforms/perplexity-computer-integrates-tradingviews-lightweight-charts/); [AlphaSignal](https://alphasignal.ai/news/perplexity-computer-now-renders-live-financial-charts-inside-your-research) (secondary; date not confirmed)

**Tableau (Pulse / Tableau Agent / Tableau Next): native Tableau viz over governed metrics**
- Tableau Agent in Pulse (formerly "Enhanced Q&A") answers from governed Pulse metrics: structured NL summary, **cites the sources behind every insight**, visualizes the most compelling insight, suggests follow-ups; Tableau+ feature that admins must enable — [Tableau Help: Ask questions in Pulse](https://help.tableau.com/current/online/en-us/pulse_ask_discover_qa.htm); [Tableau blog 2026-06-24](https://www.tableau.com/blog/tableau-pulse-enhanced-qa)
- 2026 release: Tableau Agent in Pulse now powered by GPT 5.2; GA in Tableau Cloud+ / Tableau+ Bundle — [Tableau 2026.1 features](https://www.tableau.com/2026-1-features)
- Tableau Next positioned as "agentic analytics"; conversational analytics in Slackbot; "Proactive Intelligence" listed as **coming soon** (announced, not GA) — [Tableau Next July 2026 features](https://www.tableau.com/2026-2-july-features)
- Einstein branding has been folded into "Tableau Agent" (inferred from current naming; no dated rename source found).

**Snowflake CoWork (renamed from Snowflake Intelligence) / Cortex Analyst: Vega-Lite**
- Snowflake Intelligence renamed **Snowflake CoWork** at Summit on 2026-06-02 (Cortex Code renamed CoCo); existing customers migrated automatically — [Snowflake press release](https://www.snowflake.com/en/news/press-releases/snowflake-cowork-powers-the-agentic-enterprise-as-the-personal-agent-for-knowledge-workers-to-work-smarter/); [CIO.com](https://www.cio.com/article/4179715/snowflake-recasts-its-ai-strategy-around-action-not-answers-with-cowork.html)
- CoWork generates charts automatically as **Vega-Lite**; maps use a separate MapSpec renderer. Admins customize via `vega_template` (partial Vega-Lite JSON **deterministically merged** into every chart, at agent level then semantic-view level, `override`/`extend` modes) plus free-text instructions followed "best effort". **Preview**, available to all accounts — [Snowflake docs: Customize charts in CoWork](https://docs.snowflake.com/user-guide/snowflake-cortex/snowflake-cowork/chart-customization)
- Snowflake Dashboards tiles are also built on Vega-Lite (most types incl. layered, faceted, dual-axis; no geospatial in private preview) — [Snowflake Dashboards docs](https://docs.snowflake.com/user-guide/snowflake-dashboards)

**Databricks AI/BI Genie: native Databricks visualizations**
- Genie auto-generates a visualization plus result table; user can request a chart type, edit it in a visualization pane (change type, configure), collapse/show, and add it to a new or existing AI/BI dashboard — [Databricks docs: Talk to Genie](https://docs.databricks.com/aws/en/genie/talk-to-genie)
- 2026 release note: SQL charts Genie One inserts are **read-only and appear as certified visuals** — [Azure Databricks AI/BI release notes 2026](https://learn.microsoft.com/en-in/Azure/databricks/ai-bi/release-notes/2026)

**ThoughtSpot Spotter: native ThoughtSpot answers built from search tokens**
- Spotter Classic translates questions into **search tokens**; answers show the title and tokens used, highlight token changes on follow-ups; formulas can be hovered and edited. Spotter Agent offers metadata-level explanation of how answers were calculated — [ThoughtSpot docs: Getting started with Spotter](https://docs.thoughtspot.com/cloud/10.15.0.cl/spotter-getting-started)
- From 26.11, Spotter works across a whole Liveboard (reads charts, tabs, filters; does not change charts); insight charts can be pinned to a Liveboard one at a time; SpotterViz builds Liveboards from a description — [ThoughtSpot blog: Spotter on Liveboards](https://www.thoughtspot.com/blog/spotter-on-liveboards); [SpotterViz docs](https://docs.thoughtspot.com/cloud/26.7.0.cl/spotter-viz)

**Amazon Quick Suite (formerly QuickSight, Amazon Q in QuickSight): native QuickSight visuals**
- QuickSight became Amazon Quick Suite; new UI/branding for all customers from 2025-10-09 (renamed) — [AWS BI blog](https://aws.amazon.com/blogs/business-intelligence/reimagine-business-intelligence-amazon-quicksight-evolves-to-amazon-quick-suite)
- Topics are the curated Q&A layer; answers combine multiple visuals plus an AI-generated narrative; authors (Author Pro) can build and refine visuals and calculated fields in natural language; runs on Bedrock and customer data is not used for training — [AWS docs: Generative BI Q&A](https://docs.aws.amazon.com/quick/latest/userguide/gen-bi-data-q-and-a.html); [AWS docs: Generative BI authoring](https://docs.aws.amazon.com/quicksight/latest/user/generative-bi-author-experience.html)

**Hex (Threads, Notebook Agent): native Hex SQL/Python/Chart cells**
- Notebook Agent creates and edits Python, SQL, Markdown, Pivot and Chart cells — [Hex docs: Notebook Agent](https://learn.hex.tech/docs/explore-data/notebook-view/notebook-agent)
- Threads (conversational) could only create SQL cells and charts until a March 2026 update added Python and reuse of existing project charts/queries, plus a cell viewer for generated charts and code — [Hex changelog 2026-03-24](https://learn.hex.tech/changelog/2026-03-24)

**Julius AI**
- Vendor-authored: connect Postgres/Snowflake, ask in English, get a chart without writing code; from $37/month — [Julius: Hex competitors](https://julius.ai/articles/hex-competitors) (marketing; rendering tech not found)

### Inferences
- Every product that targets **embedding in other apps or clients** (Google CA API, Snowflake CoWork, Fabric's run-step spec) converges on a **declarative, data-bound chart spec** rather than images or code. Fabric's note that clients "can reconstruct the chart from that specification" is the same design an embedding chatbot needs.
- Code-execution charts (ChatGPT, Gemini Sheets, Perplexity Labs) maximize chart-type breadth but yield images or opaque components that are hard to edit, theme, pin or govern. Gemini Sheets' charts are explicitly non-editable and disconnected from data.
- Google's design is a useful hybrid: the model may *use Python* internally, but the *product contract* is Vega-Lite JSON.
- Snowflake's `vega_template` deterministic merge is a concrete pattern for brand theming without trusting the LLM with styling.

### Gaps
- Exact client rendering library for ChatGPT's interactive charts is not publicly documented (not found).
- Whether Claude's 2026 inline visuals are SVG/HTML/React is not stated in Anthropic's announcement; the analysis tool's chart library is not officially documented.
- Fabric run-step spec format (proprietary JSON vs Vega-Lite) is not specified on the page.
- Tableau Agent and Spotter internal rendering are native engines; no public detail on the intermediate representation.
- Power BI "next era" Copilot blog returned HTTP 403; standalone Copilot GA status not verified here.

## Q2. Which products allow conversational refinement, drill-down or filtering, and how?

### Takeaway
Conversational refinement via follow-up turns is universal. Direct-manipulation editing (change chart type, edit filter values, format columns) and pinning to dashboards are available only in BI-native products (Genie, Power BI, ThoughtSpot, Quick Suite, Excel). Pure assistants offer hover tooltips at most, and true drill-down inside a chat chart is rare; it is usually done by asking a follow-up question.

### Cited Findings
- **Databricks Genie**: thread context lets users refine (e.g., add a date filter); edit a previous question; regenerate; suggested follow-ups; **applied filters shown with each response and their values are editable**; column formatting; edit visualization type; download CSV (~1 GB) and PNG; add to dashboard; Agent mode produces PDF reports with visualizations and citations. No separate drill-down feature described. Results persist 30 days — [Databricks: Talk to Genie](https://docs.databricks.com/aws/en/genie/talk-to-genie)
- **ChatGPT**: hover values on interactive charts; expandable view; refinement by follow-up prompt — [OpenAI Help](https://help.openai.com/en/articles/8437071-data-analysis-with-chatgpt); [OpenAI May 2024](https://openai.com/index/improvements-to-data-analysis-in-chatgpt)
- **Claude**: users can explore inline visuals, ask for adjustments, dig deeper; examples include an adjustable compound-interest curve — [Claude blog](https://claude.com/blog/claude-builds-visuals)
- **Fabric data agent**: hover tooltips; chart type chosen by agent or by naming it in the question — [Microsoft Learn](https://learn.microsoft.com/fabric/data-science/data-agent-visuals)
- **Power BI Copilot**: answers in the Copilot pane **do not apply the report's current filters/slicers** — [Microsoft Learn: Copilot ask data question](https://learn.microsoft.com/power-bi/create-reports/copilot-reports-overview)
- **ThoughtSpot**: follow-ups highlight token changes; formulas editable in Spotter; pin insight charts to Liveboards — [ThoughtSpot docs](https://docs.thoughtspot.com/cloud/10.15.0.cl/spotter-getting-started)
- **Tableau Pulse agent**: suggested follow-up questions; looks across grouped metrics — [Tableau Help](https://help.tableau.com/current/online/en-us/pulse_ask_discover_qa.htm)
- **Perplexity Computer** finance charts: zoom and pan — [FX News Group](https://fxnewsgroup.com/forex-news/platforms/perplexity-computer-integrates-tradingviews-lightweight-charts/)
- **Gemini in Sheets**: no editing after insert; regenerate to change — [Google Workspace Updates](https://workspaceupdates.googleblog.com/2025/01/generate-charts-and-insights-with-gemini-google-sheets.html)
- **Amazon Quick Suite**: authors refine visuals in NL — [AWS docs](https://docs.aws.amazon.com/quicksight/latest/user/generative-bi-author-experience.html)
- **Snowflake CoWork**: user-level chart editing not covered in the customization doc (gap); styling is admin-controlled — [Snowflake docs](https://docs.snowflake.com/user-guide/snowflake-cortex/snowflake-cowork/chart-customization)

### Inferences
- Genie's "editable applied-filter chips" is the most transferable pattern for a chatbot: it turns a refinement into a deterministic re-query instead of another LLM turn, which is cheaper and more predictable.
- A declarative spec makes these deterministic edits (swap mark type, change filter, retheme) possible on the client without re-calling the model; images make them impossible.

### Gaps
- No source found describing click-to-drill-down within a chat-embedded chart in any of these products.
- ChatGPT and Claude export options for charts (PNG/SVG download) were not confirmed from official docs in this pass.

## Q3. How do they establish trust: showing the query, verified/semantic-model answers, explanations?

### Takeaway
BI and data-cloud vendors converge on four mechanisms: (1) **show the generated SQL/DAX/code**, (2) **curated "verified/trusted" answers** that a human author pre-approved, labeled in the UI, (3) **grounding in a semantic layer or governed metrics**, and (4) **feedback/review loops** to authors. General assistants rely mostly on showing the code they ran.

### Cited Findings
- **Genie**: "Show code" reveals generated SQL; Analysis section shows interpretation, relevant data, referenced SQL example and "thinking steps"; rerun SQL without regenerating; **Trusted** label when an author-provided parameterized query or UC function was used; caveat that Genie "can occasionally match a question to the wrong trusted asset"; feedback (Yes / Fix it / Request review) visible to managers — [Databricks: Talk to Genie](https://docs.databricks.com/aws/en/genie/talk-to-genie); [Databricks: Trusted assets](https://docs.databricks.com/aws/en/genie/trusted-assets)
- **Snowflake Cortex Analyst**: Verified Query Repository of question→SQL pairs in the semantic model YAML; inaccurate verified queries "can negatively impact" accuracy; verified queries in semantic views (2026-04-05); optimization from verified queries (Preview, 2025-12-02) — [Snowflake VQR docs](https://docs.snowflake.com/LIMITEDACCESS/snowflake-cortex/cortex-analyst-vqr); [Release note 2026-04-05](https://docs.snowflake.com/en/release-notes/2026/other/2026-04-05-semantic-views-verified-queries); [Release note 2025-12-02](https://docs.snowflake.com/release-notes/2025/other/2025-12-02-cortex-analyst-optimization)
- **Power BI**: **verified answers** are curated visuals an author marks as the answer to predefined phrases, then Copilot references them — [Microsoft Learn: Copilot reports overview](https://learn.microsoft.com/power-bi/create-reports/copilot-reports-overview)
- **Fabric data agent**: expandable intermediate steps including generated query code; read-only SQL/DAX/KQL; DAX generator relies on semantic-model metadata and "Prep for AI" and ignores agent-level instructions — [Microsoft Learn: how to create](https://learn.microsoft.com/fabric/data-science/how-to-create-ai-skill); [Microsoft Learn: semantic model source](https://learn.microsoft.com/fabric/data-science/data-agent-semantic-model)
- **Tableau Pulse agent**: grounded in governed metrics; cites sources behind every insight — [Tableau Help](https://help.tableau.com/current/online/en-us/pulse_ask_discover_qa.htm)
- **ThoughtSpot**: visible search tokens and editable formulas — [ThoughtSpot docs](https://docs.thoughtspot.com/cloud/10.15.0.cl/spotter-getting-started)
- **Quick Suite**: curated Topics; AI narrative summarizing the visuals; customer data not used for training — [AWS docs](https://docs.aws.amazon.com/quick/latest/userguide/gen-bi-data-q-and-a.html)
- **Hex**: cell viewer to inspect generated charts and code — [Hex changelog 2026-03-24](https://learn.hex.tech/changelog/2026-03-24)
- **ChatGPT / Gemini Sheets**: Python code is run and can be inspected (ChatGPT); Gemini help page mentions Show/Hide code — [OpenAI Help](https://help.openai.com/en/articles/8437071-data-analysis-with-chatgpt); [Google Docs Help](https://support.google.com/docs/answer/14356410?hl=en)

### Inferences
- The industry-standard trust bundle for an enterprise chatbot is: SQL disclosure, a trust label distinguishing curated vs generated answers, row/truncation disclosure, and a path to report a wrong answer. Neuron's Data Gateway already shows SQL plus a trust label (per this repository's task history, not external sources), which matches this pattern; the chart layer should carry the same provenance rather than replace it.
- Charts themselves rarely carry provenance; the provenance sits next to the result table. A chart that silently truncates (Fabric: 200 rows) undermines trust unless the truncation is disclosed.

### Gaps
- Whether Power BI's standalone Copilot shows DAX for chat answers by default was not verified (blog fetch returned 403).

## Q4. What failure modes or criticisms are reported?

### Takeaway
Reported weaknesses are consistent: non-determinism, wrong chart or method choice, wrong trusted-asset match, silent row truncation, limited and unthemeable chart types, charts that do not travel to other clients, and charts that are static or disconnected from data.

### Cited Findings
- ChatGPT may pick an analysis method or chart type that does not match intent first time; sandbox has no network access — [OpenAI Help](https://help.openai.com/en/articles/8437071-data-analysis-with-chatgpt)
- Genie: responses non-deterministic, errors/hallucinations possible; may match wrong trusted asset; does not interpret results — [Databricks](https://docs.databricks.com/aws/en/genie/talk-to-genie)
- Fabric: charts truncated to the first 200 rows; 9 chart types; no styling; rendered charts unavailable in SDK/M365 Copilot/Teams/Foundry; conversational answers return partial tables (community report of 36-row result cut short; third-party claim of 25-row/25-column default) — [Microsoft Learn](https://learn.microsoft.com/fabric/data-science/data-agent-visuals); [Fabric community thread](https://community.fabric.microsoft.com/t5/Fabric-platform/Fabric-Data-Agent-Only-Returns-25-Rows/td-p/4856317); [Atlan (third-party, unverified)](https://atlan.com/know/microsoft-fabric/what-are-fabric-data-agents/)
- Looker: heatmaps, maps and tooltip charts "possibly unpredictable"; non-Vega chart types unsupported; 5,000-row cap — [Looker docs](https://docs.cloud.google.com/looker/docs/studio/conversational-analytics-looker)
- Snowflake: free-text chart instructions are best effort; `vega_template` applies broadly with no per-question or per-chart-type filtering — [Snowflake docs](https://docs.snowflake.com/user-guide/snowflake-cortex/snowflake-cowork/chart-customization)
- Power BI Copilot ignores the report's active filters/slicers in answers — [Microsoft Learn](https://learn.microsoft.com/power-bi/create-reports/copilot-reports-overview)
- Gemini Sheets charts are static images, disconnected from data, not editable — [Google Workspace Updates](https://workspaceupdates.googleblog.com/2025/01/generate-charts-and-insights-with-gemini-google-sheets.html)
- Perplexity Labs runs take around 10 minutes — [TechCrunch](https://techcrunch.com/2025/05/29/perplexitys-new-tool-can-generate-spreadsheets-dashboards-and-more/)
- Power BI Copilot usefulness questioned in community forum threads — [Fabric community: Copilot usefulness](https://community.fabric.microsoft.com/t5/Service/Copilot-Usefulness/m-p/5006865) (anecdotal; not read in full)

### Inferences
- Row caps (200 / 5,000) imply all these products aggregate before charting; the LLM never sees or plots raw large data. A smaller product should do the same: aggregate in SQL, cap and disclose.
- Vendors restrict chart vocabularies (Fabric 9 types, Looker "fully supported" = 3) to keep reliability high. Breadth is less valuable than predictable rendering.

### Gaps
- No independent, quantitative benchmark of chart correctness across these products was found.

## Comparison table (as of 2026-12-20)

| Product | Chart generation | Rendering tech (public) | Hover | Edit/refine | Filter / drill | Export | Pin to dashboard | Trust features | Status |
|---|---|---|---|---|---|---|---|---|---|
| ChatGPT data analysis | Model writes Python (pandas + matplotlib) | matplotlib image; interactive view for bar/line/pie/scatter (renderer not disclosed) | Yes (interactive types) | Follow-up prompt | Via prompt | Not verified | No | Code visible | GA (interactive since May 2024) |
| Claude | JS analysis tool; React/HTML artifacts; inline visuals | Not officially disclosed (Recharts in artifacts, inferred) | Yes (interactive visuals) | Follow-up prompt | Via prompt | Artifacts shareable/downloadable | No | Code visible in artifacts | Inline visuals Beta (2026-03) |
| Copilot in Excel | Agent Mode builds native objects | Native Excel charts/PivotTables | Native | Native editing + prompt | Slicers | Native Excel | N/A | Changes visible in workbook | GA (Jan 2026) |
| Power BI Copilot | Maps to native visuals / report pages; DAX | Native Power BI visuals | Native | Native + prompt | Ignores page filters in pane | Native | Report pages | Verified answers, field outline, DAX | Copilot GA; Q&A retiring Dec 2026 |
| Fabric data agent | Agent chooses chart from query result | Fabric Visuals; spec in run steps | Yes | Prompt only; no styling | Prompt | Not stated | No | Steps + generated SQL/DAX/KQL | Charts in Fabric UI only |
| Gemini in Sheets | Python execution | Static image | No | Regenerate only | No | Insert into sheet | No | Show code | GA (2025) |
| Looker / CA API | Sub-agent runs Python to emit Vega-Lite | Vega-Lite JSON (or SVG) | Client-dependent | Prompt | Prompt | Client-dependent | Not stated | Semantic model (LookML) | API versions v1alpha/v1beta |
| Perplexity | Code execution (Labs); inline finance charts | TradingView Lightweight Charts (Computer) | Yes (finance) | Prompt | Zoom/pan | Assets tab download | No | Web citations | Labs GA 2025 |
| Tableau Pulse agent / Next | Native viz over governed metrics | Tableau native | Native | Follow-ups | Metric-based | Not verified | Pulse/Next | Governed metrics, cited sources | GA in Tableau+; Next features partly "coming soon" |
| Snowflake CoWork | Agent emits Vega-Lite; MapSpec for maps | Vega-Lite + `vega_template` merge | Not verified | Prompt | Prompt | Not verified | Snowflake Dashboards (Vega-Lite) | Semantic views, verified queries | Chart customization Preview |
| Databricks Genie | SQL → native visualization | Databricks AI/BI native | Yes | Edit chart type, format, edit filter values, regenerate | Editable filter chips | CSV ~1 GB, PNG, PDF (Agent mode) | Yes | Show SQL, Trusted label, Analysis steps, feedback/review | GA (Agent mode / subagents partly Beta) |
| ThoughtSpot Spotter | Search tokens → native answer | ThoughtSpot native | Native | Edit formulas, follow-ups | Liveboard filters (read) | Not verified | Pin to Liveboard | Visible tokens, formula explanations | GA (26.x) |
| Amazon Quick Suite | Topics + Q → native visuals + narrative | QuickSight native | Native | NL refine (authors) | Native | Native | Dashboards | Curated Topics, narrative | Renamed Oct 2025 |
| Hex | Agent writes SQL/Python/Chart cells | Hex native chart cells | Native | Edit cells | Native | Native | Hex apps | Inspect generated code | Threads Python added Mar 2026 |

## Patterns relevant to a smaller enterprise chatbot (Neuron)
(These are inferences synthesized from the cited findings above.)
1. **Separate query from presentation.** Every BI-grade product runs governed SQL first, aggregates, caps rows, and only then picks a visual. The LLM's chart job is choosing encoding, not computing numbers.
2. **Ship a declarative spec, not code or images, across the API boundary.** Google (Vega-Lite), Snowflake (Vega-Lite) and Fabric (spec in run steps) all do this for embedding. It enables deterministic theming (Snowflake `vega_template`), client-side edits (Genie-style chart-type swap and filter chips) and portability to other clients.
3. **Constrain the vocabulary.** Reliable products support few chart types well (Fabric 9; Looker 3 "fully supported"). Start with bar/line/area/scatter/pie/table and a KPI tile.
4. **Disclose provenance next to every chart.** SQL, trust label (verified vs generated), source tables, truncation notice, feedback button.
5. **Deterministic refinements beat LLM round trips.** Editable filter values, chart-type switch, sort and format can be client-side over the same result set.
6. **Pinning/dashboards are a BI-native feature,** not table stakes for assistants. ChatGPT, Claude, Gemini and Perplexity do not pin to live dashboards; only data platforms do. It is a later-phase feature for Neuron.
7. **Avoid code-execution charts for an enterprise chatbot** without a sandbox story: the code path (ChatGPT, Gemini, Perplexity Labs) requires a sandbox and produces non-editable output, and Neuron's security model forbids eval/shell tools (from the repository's CLAUDE.md, not external sources).
