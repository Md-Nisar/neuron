# DG-E02 Trust: how established products earn trust in data answers

Written 2026-12-10. Research only: nothing here is decided or built until an ADR or a backlog
story says so. It informs the DG-E02 stories in `docs/product/NEURON_DATA_GATEWAY_BACKLOG.md`.

**Verdict.** Every major product converges on the same four moves, and DG-E02 already names
three of them (handoff P2, `STRUCTURED_DATA_DECISION_AND_HANDOFF.md`):

1. **Governed metrics, compiled, not written.** The agent picks a metric, dimensions and filters;
   a semantic layer compiles the SQL. No model writes it.
2. **A visible trust mark** that separates a curated answer from a generated one.
3. **An explanation the user can open:** the fields, filters, calculation and SQL behind a number.
4. **One agent over documents and data,** routing between a search tool and a data tool.

The gap no product closes in public: **checking that the numbers in the prose are the numbers the
query returned.** Snowflake's own docs say citation accuracy is not guaranteed. Neuron already
validates knowledge citations in code (RAG-05), so doing the same for data is the natural
differentiator, and the one story here with no vendor precedent.

## What each product does

Vendor pages are marketing unless they are documentation; claims are marked as each source makes
them. All pages were found on 2026-12-10.

| Product | Governed metrics | Trust mark | Explanation | Documents + data |
| --- | --- | --- | --- | --- |
| **dbt Semantic Layer** (MetricFlow, dbt MCP) | `query_metrics` takes `metrics`, `group_by` (with a time grain), `where`, `order_by`, `limit`; never SQL. `get_metrics_compiled_sql` returns the SQL without running it | Metrics defined in code, under review | The compiled SQL | No |
| **Cube** | Agents choose certified metrics and dimensions; Cube compiles the query under the asker's permissions (vendor) | "Certified" metrics | Vendor says "explainable"; no detail found | Via MCP to other agents |
| **Snowflake Cortex Analyst** | Semantic model or view; *verified queries* reused for similar questions | Verified query repository | A section on "verified queries used in the response" (heading only found) | **Cortex Agents** route between Analyst (SQL) and Cortex Search (documents), then reason over both, with citations; docs warn citations are not guaranteed accurate |
| **Databricks Genie** | Example SQL and SQL functions as *trusted assets* | **"Trusted"** label when a domain expert's parameterised SQL or function produced the answer; example SQL that only guides generation is not marked | Not confirmed from docs | Genie Agents (separate) |
| **Looker Conversational Analytics** | LookML is the source of truth: joins, filters, aggregation and permissions all come from the model; "golden queries" for critical questions | Implicit (LookML) | **"How was this calculated?"**: fields used, calculations, filters, sort; a Code tab for generated Python. Google reports up to two-thirds fewer errors with the semantic layer (internal testing) | No |
| **Power BI Copilot** | AI data schema (a curated subset of the model), linguistic modelling (synonyms) | **Verified answers:** an author ties trigger phrases to an approved visual; model marked "Approved for Copilot" | The visual itself | No |
| **ThoughtSpot Spotter** | Search tokens over a modelled semantic layer ("deterministic by design", vendor) | Users mark answers correct or coach wrong ones | **The tokens** behind each answer are shown and editable; a "double-check" action | Liveboards as context |

## Checking numbers against results

No vendor documents a code check of numeric claims. Research does:

- **AggChecker** (*Verifying Text Summaries of Relational Data Sets*, 2018): each numeric claim is
  translated to SQL and verified if the result rounds to the stated value; about a third of
  real-world summaries held an erroneous claim.
- **ClaimDB** (2026): a benchmark of claims checked against large databases, because earlier
  benchmarks used tables small enough to fit in a prompt.
- **SQLHD** (2025 preprint): hallucination detection for text-to-SQL without gold answers.

The common pattern: run the query, extract every number from the answer, and compare with
rounding tolerance against the executed result. Neuron is simpler than any of these: the query
already ran and its result is in the run, so the check needs no model and no new query.

## What this means for DG-E02

| Learning | Where it goes |
| --- | --- |
| Compile metrics from the model, with joins only along declared relationships and a closed filter vocabulary (dbt, Cube, Looker) | DG-02.01 `query_metric` compiler |
| Prefer the certified path; generated SQL is the labelled fallback (Genie, Cortex Analyst, Power BI) | DG-02.02 tool guidance and measurement |
| Cite the query behind each number, validated in code like knowledge citations | DG-02.03 data citations |
| Check numbers in the prose against cited results (research; no vendor) | DG-02.04 numeric check |
| An openable explanation: SQL, tables, terms, filters, trust, "ran as" (Looker, ThoughtSpot, Genie) | DG-02.05 explanation card |
| One agent over both kinds of evidence, each cited (Cortex Agents) | DG-02.06 combined answers |

**Not adopted.** Editable tokens (ThoughtSpot) and user coaching (ThoughtSpot, Power BI) need an
authoring UI Neuron does not have; promotion of reviewed answers (DG-04.04) covers the curation
need. Python analysis (Looker's Code tab) is outside ADR 0016's single read-only statement.

## Sources

- dbt MCP `query_metrics`: https://glama.ai/mcp/servers/dbt-labs/dbt-mcp/tools/query_metrics
- dbt MCP server: https://cdn.jsdelivr.net/gh/dbt-labs/dbt-mcp@main/README.md
- dbt Semantic Layer JDBC API (compile without running): https://docs.getdbt.com/docs/dbt-apis/sl-jdbc
- Cube, governed AI data access: https://cube.dev/articles/governed-ai-data-access
- Cube, analytics MCP server: https://cube.dev/articles/analytics-mcp-server
- Atlan on Cube: https://atlan.com/know/ai-agent/semantic-layer/cube-semantic-layer/
- Snowflake verified query repository: https://docs.snowflake.com/user-guide/snowflake-cortex/cortex-analyst/verified-query-repository
- Snowflake Cortex Agents: https://docs.snowflake.com/user-guide/snowflake-cortex/cortex-agents
- Databricks Genie trusted assets: https://docs.databricks.com/aws/en/genie/trusted-assets
- Looker Conversational Analytics overview: https://docs.cloud.google.com/looker/docs/2610/conversational-analytics-overview
- Looker data agents: https://docs.cloud.google.com/looker/docs/conversational-analytics-looker-data
- Looker semantic layer and gen AI: https://cloud.google.com/blog/products/business-intelligence/how-lookers-semantic-layer-enhances-gen-ai-trustworthiness
- Power BI, prepare data for AI: https://learn.microsoft.com/power-bi/create-reports/copilot-prepare-data-ai
- ThoughtSpot Spotter, getting started: https://docs.thoughtspot.com/cloud/latest/spotter-getting-started
- ThoughtSpot on trust in AI analytics: https://www.thoughtspot.com/blog/ai-analytics
- Apache Ossie (formerly Open Semantic Interchange): https://ossie.apache.org/updates/ossie-enters-apache-incubator/
- AggChecker: https://arxiv.org/pdf/1804.07686
- ClaimDB: https://arxiv.org/html/2601.14698v1
- SQLHD: https://arxiv.org/abs/2512.22250
