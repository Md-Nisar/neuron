# Databricks: Genie Agents (formerly Genie spaces) and Unity Catalog metric views

Product study, 2026-12-11, read from Databricks' own documentation (17 pages). Part of the survey
indexed in [`README.md`](README.md). Quotes are verbatim; page text is the vendor's own claim.

**Coverage.** Several old URLs now serve renamed pages ("Genie Agents were formerly known as Genie
Spaces"). The current pages are cited. "Talk to Genie" was read verbatim up to about 80% of the page
and in summary after that.

## 1. Architecture

- "Genie Agents use a compound AI system to interpret business questions and generate answers"
  ([concepts][concepts]).
- **Context sent per question:** Unity Catalog table and column metadata (including keys), the
  agent's knowledge store, example SQL, SQL functions, general instructions, and the chat history,
  trimmed at token limits.
- **SQL generation:** the model "identifies the relevant columns and instructions; next, it plans
  the SQL generation; and finally, it combines the parts into a single query" ([talk][talk]).
- **Inspect (preview):** "Authors smaller SQL statements to verify specific aspects of the query",
  then may improve the query ([concepts][concepts]).
- **Other steps:** results are summarised and follow-ups suggested. "Retries are handled
  automatically". There is no documented intent classifier.
- **Modes:** Chat mode (one SQL query, "structured data only") and Agent mode, which "creates a
  research plan, runs multiple SQL queries", may use documents and MCP connectors, and may call
  sub-agents.
- **Layers:** the knowledge store is per agent and does "not affect Unity Catalog metadata". Metric
  views are a separate, catalog-wide layer ([agent metadata][meta]).

## 2. Semantic layer

**Per agent** ([tune quality][tune]):

- Attached tables, views and metric views. "Genie does not query tables or Unity Catalog functions
  that are not attached" ([set up][setup]).
- Table and column descriptions and column synonyms; columns can be hidden.
- Format assistance (sampled values) and entity matching (distinct values of string columns).
- Joins typed many-to-one, one-to-many or one-to-one.
- SQL expressions of three kinds, Filters, Measures and Fields, each with a name, code, synonyms and
  instructions.
- Example SQL, optionally with typed parameters, and SQL functions registered in Unity Catalog.
- One block of general instructions.

**Limits:**

- 100 instructions and 200 knowledge-store snippets per agent.
- 50 tables or views per agent.
- Entity matching covers "up to 120 columns", each with "up to 1,024 distinct values".

**Guidance:** "Prioritize SQL expressions and example SQL over text instructions"; "Use text
instructions only as a last resort" ([best practices][bp]).

**Metric views:**

- "Metric views are the core implementation of Unity Catalog semantics" ([metric views][mv]).
- Queries must use `MEASURE()` ("All measure evaluations … must use the MEASURE aggregate
  function"), and `SELECT *` is not supported ([query][mvq]).
- "Each field or measure can have up to 10 synonyms", which Genie imports ([agent metadata][meta]).

**Versions and certification:**

- Agents are versioned with bundles across development, staging and production ([best
  practices][bp]). There is no built-in history.
- "Certification uses the Unity Catalog system.certification_status governed tag" ([set up][setup]).

## 3. Ambiguity and clarification

- **Prompt-guided.** Authors are told to "Prompt Genie to ask clarification questions" with an
  instruction ([best practices][bp]).
- **Default:** "If Genie can't generate an answer, it can ask follow-up questions to clarify before
  providing a response" ([concepts][concepts]).
- **Scope:** questions such as "Why were sales low this quarter?" are listed as ones Genie cannot
  answer. Unattached tables cannot be reached.
- **What the user sees:** the Analysis panel shows "Understanding the question" (key terms
  recognised), the data found, the SQL example referenced and the "Thinking steps". Filters are shown
  and can be edited ([talk][talk]).
- **Values:** entity matching maps "Florida" to `FL`. This matches values; it is not an ask-back.
- **Not found:** a configurable threshold, or a code check of terms against the glossary.

## 4. Documents and data

- "In Chat mode, Genie works with structured data only" ([concepts][concepts]).
- In Agent mode, up to 10 attached volumes (PDF, Office, Markdown, text) are indexed. "The Genie
  Agent retrieves the file content that is most relevant to the question and adds it to the agent's
  context", and answers can cite the page ([volumes][volumes]).
- Agent mode "reasons over that content together with any structured data". Whether documents shape
  SQL or asking back is not stated.
- MCP connectors (Google Drive, Microsoft 365, Slack, GitHub and others) are available only in Agent
  mode ([external tools][tools]).

## 5. Trust and verification

- "Trusted assets are example SQL queries and SQL functions that provide verified answers"
  ([tune][tune]).
  - A parameterised query counts as verified only when its exact text is used.
  - Genie cannot see or change a function's SQL.
  - Databricks warns that "Genie can match your question to an incorrect function or query".
- "Show code" is available on every answer.
- **Feedback:** "Yes", "Fix it" and "Request review". Feedback is visible to managers. "Genie does
  not automatically learn or change its behavior in response to feedback" ([talk][talk]).
- **Curation:**
  - An editor can save a question and its SQL as an example ([monitor][monitor]).
  - "Knowledge mining" suggests SQL expressions after a thumbs-up, "to agent managers for review and
    approval".
  - Suggested queries from workspace history can be accepted or rejected.

## 6. Evaluation

From [monitor][monitor]:

- Up to 500 benchmark questions, each with an optional "Evaluation note" and reference SQL.
- Questions "run as new conversations".
- "an LLM judge reviews each response as a whole and rates it Good or Bad", grading "on meaning".
  Manual override is allowed.
- Results are kept "for one week".
- "Genie does not use benchmark questions or SQL to improve its context" ([concepts][concepts]).

Guidance: "Add at least five benchmark questions". A monitor tab and a weekly digest track usage. No
CI gate is documented.

## 7. Security and governance

- **Two credentials:** "The generated SQL query runs on the SQL warehouse using the compute
  credentials embedded by the agent author", but "Unity Catalog evaluates data access as the end
  user's own identity" ([concepts][concepts]). "Any question about data a user cannot access returns
  an empty response."
- **Read-only:** "Generated queries are always read-only" ([concepts][concepts]).
- **Row filters and masks** apply per user "regardless of how the Genie Agent is shared". A row
  filter keeps a table out of entity matching ([set up][setup], [tune][tune]).
- **Known failure:** if the author leaves, "their embedded credentials are no longer valid, and
  queries fail for everyone" ([troubleshooting][ts]).
- **Data sent to the model:**
  - "the natural language prompt, table names and descriptions, relevant values, general
    instructions, example SQL queries, and SQL functions".
  - Partner models use "zero data retention endpoints" ([trust][trust]).
- **Limits:**
  - SQL queries are cancelled after 5 minutes, and messages after 30 minutes ([troubleshooting][ts]).
  - CSV downloads are capped at about 1 GB.
  - Sub-agents: five levels and 20 runs per question.
- **Prompt injection** from attached documents or MCP content is not addressed in the pages read.

## 8. Stated limits

- "AI models can make mistakes, misunderstand intent, and hallucinate" ([trust][trust]).
- Genie "does not interpret query results or offer recommendations".
- "Too many instructions can reduce effectiveness".
- "Previous interactions might influence Genie's responses".
- Prompts are wrapped in English.
- The Supervisor Agent "is a legacy offering", whose web search asks the user to approve each call
  ([supervisor][sup]).

## 9. What Neuron can borrow

1. **Typed SQL expressions over prose.** Filters, Measures and Fields, each with synonyms and an
   instruction, map onto the Ossie model's metrics and filters. A term defined in a document could be
   promoted into one of them.
2. **Parameterised verified queries:** the model fills typed parameters and does not rewrite the
   metric.
3. **Feedback never changes behaviour by itself.** It proposes, and a manager approves. This matches
   DG-04.04.
4. **Benchmarks are kept out of the context.** This matches Neuron's frozen held-out sets. A
   per-question "evaluation note" is a cheap way to grade answers that have more than one valid form.
5. **Data access as the end user, with an explicit warning against an author's credential.**
   Neuron's caller-role design avoids the failure Databricks documents.
6. **Show the recognised key terms to the user.** This is where Neuron could say which terms it
   matched, asked back on, or took from a document.
7. **Hard caps on context size, a query timeout and a message timeout.**
8. **No documented code-level term check.** Neuron's check on the user's words remains stricter
   than what Databricks documents.

## 10. Unity Ontology, open-sourced 2026-12-16 (note, not yet studied)

Databricks renamed Genie Ontology to **Unity Ontology**, built it into Unity Catalog and
open-sourced its core on the `ontology` branch of Unity Catalog OSS ([blog][uo-blog],
[press release][uo-press], [code][uo-code]). These notes come from the announcement only. No code
was read or run.

- **What it is.** A governed context layer, holding:
  - domains, with delegated stewards;
  - definition **Pages**, with synonyms and a draft or published state;
  - learned **Ontology Snippets**, which stay linked to their sources;
  - metric views.
- **What is open source.** The data model, the APIs for Domains, Pages and Snippets, and the
  Ontology MCP server. The license is not stated. The automatic learning, Ontology Manager and
  Unity Gateway appear to stay in the Databricks product.
- **How agents use it.** MCP clients call:
  - `ontology_search` to read;
  - `ontology_create_page` to propose a Page, which stays a draft until a person publishes it;
  - `ontology_submit_feedback` to report which context was used.

  Every read is checked against the caller's Unity Catalog permissions.
- **Context only.** It does not run queries. Answering is left to Genie or another agent.
- **Standards.** Import and export in RDF, OWL and OKF. Ossie, the format the gateway reads, is
  "coming soon" in the blog, though the press release lists it as supported.
- **Against Neuron's Data Gateway:**
  - It overlaps the gateway's semantic store and the promotion of reviewed answers (DG-04.04).
  - It has no counterpart to the gateway's SQL validation, value check, or read-only execution
    under the caller's database role.
  - Through an Ossie export it could become a source for a gateway semantic model, with no new
    code.
- **Not known.** Whether the open-source branch runs without a Databricks workspace. How the
  vendor benchmark was run (91% for Genie with Unity Ontology, against 45% and 58% for two
  frontier agents).

The research questions are in #828, which is deferred until the code is shown to run on its own,
the Ossie export ships, or a deployment that uses Unity Catalog asks for it.

[uo-blog]: https://www.databricks.com/blog/introducing-unity-ontology-open-governed-context-layer-enterprise-ai
[uo-press]: https://www.databricks.com/company/newsroom/press-releases/databricks-introduces-unity-ontology-open-governed-context-every
[uo-code]: https://github.com/unitycatalog/unitycatalog/tree/ontology

## Sources

[concepts]: https://docs.databricks.com/aws/en/genie-agents/concepts
[bp]: https://docs.databricks.com/aws/en/genie/best-practices
[setup]: https://docs.databricks.com/aws/en/genie/set-up
[monitor]: https://docs.databricks.com/aws/en/genie/benchmarks
[api]: https://docs.databricks.com/aws/en/genie/conversation-api
[mv]: https://docs.databricks.com/aws/en/metric-views/
[sup]: https://docs.databricks.com/aws/en/generative-ai/agent-bricks/multi-agent-supervisor
[tune]: https://docs.databricks.com/aws/en/genie-agents/tune-quality
[trust]: https://docs.databricks.com/aws/en/databricks-ai/databricks-ai-trust
[ts]: https://docs.databricks.com/aws/en/genie-agents/troubleshooting
[talk]: https://docs.databricks.com/aws/en/genie-agents/talk-to-genie
[meta]: https://docs.databricks.com/aws/en/uc-semantics/agent-metadata
[mvq]: https://docs.databricks.com/aws/en/uc-semantics/metric-views/query
[tools]: https://docs.databricks.com/aws/en/genie-agents/external-tools
[volumes]: https://docs.databricks.com/aws/en/genie-agents/volumes

**Read:**
- All the pages linked above, plus the [Genie overview](https://docs.databricks.com/aws/en/genie/)
  and the [API page][api].
- Several of these URLs now serve the renamed "Genie Agents" pages.

**Not read:**
- Genie One and Genie Ontology.
- The Agent mode API reference.
- The metric-view YAML reference, joins and relationships pages.
- Budgets, bundles and the audit-log page.
