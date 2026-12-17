# How established data agents are built, and what Neuron should take from them

Survey, 2026-12-11. Each product's full documentation, engineering blog or paper was read, with
verbatim quotes and links, so that Neuron's Data Gateway borrows proven designs rather than
reinventing them. The trigger was DG-02.10: a term defined in the user's handbook was asked back by
the gateway (see [`../document-defined-terms-and-clarification.md`](../document-defined-terms-and-clarification.md)).

| Note | Products |
| --- | --- |
| [snowflake-cortex.md](snowflake-cortex.md) | Cortex Analyst, semantic views, Cortex Agents |
| [databricks-genie.md](databricks-genie.md) | Genie Agents, Unity Catalog metric views |
| [microsoft-fabric-data-agent.md](microsoft-fabric-data-agent.md) | Fabric data agent, Power BI Copilot |
| [google-looker-bigquery.md](google-looker-bigquery.md) | Looker Conversational Analytics, BigQuery data agents, CA API |
| [amazon-bedrock-and-quick.md](amazon-bedrock-and-quick.md) | Bedrock Knowledge Bases (structured), Quick Sight Topics |
| [vanna-and-wrenai.md](vanna-and-wrenai.md) | Vanna, WrenAI (open source) |
| [dataherald-uber-linkedin.md](dataherald-uber-linkedin.md) | Dataherald (open source), Uber QueryGPT, LinkedIn SQL Bot |
| [duckdb-dux.md](duckdb-dux.md) | DuckDB dux, local "drag in a file and ask" (note, 2026-12-17; #830) |
| [nvidia-auto-ontology-1.4.md](nvidia-auto-ontology-1.4.md) | NVIDIA Auto-Ontology 1.4.0, its MCP server and evaluation toolkit (note, 2026-12-17; #835) |

**Limits.**
- Vendor pages state the vendors' own claims, and products change quickly.
- Each note lists the pages read, those that failed (Snowflake's blog, Pinterest's post, several
  AWS Quick Sight pages) and those not read.
- Where a page was read only in summary, the note says so.

## Side by side

| | Business terms live in | Verified queries | Asking back | Documents with data | Data access at query time |
| --- | --- | --- | --- | --- | --- |
| Snowflake | Semantic view: synonyms (unique per model), metrics, filters | Repository; marked in the response; held out when evaluated | `suggestion` response when it cannot write SQL; instructions mark `UNCLEAR` | Agent combines Search and Analyst results | Caller's roles, with row access and masking policies |
| Databricks | Knowledge store: SQL expressions with synonyms; metric views | Trusted assets: example SQL and functions | Prompt-guided; when it can't answer | Agent mode only: documents as context | End user's identity for data; author's credential for compute |
| Microsoft | Instructions, topics, descriptions; no synonym object | Power BI verified answers (not a security control) | Prompt-guided, "no guarantee" | Not supported | Requesting user's identity, with row- and column-level security |
| Google | LookML; glossary with synonyms | Run "exactly as written", marked verified | Model may ask; defaults as instructions | PDFs mentioned, mechanism not described | User's own permissions |
| Amazon | Generation context (descriptions, curated queries) | Curated queries as context | Not documented | Separate knowledge bases | **One service role** |
| WrenAI | MDL in Git; knowledge files | Confirmed pairs as files | Agent's choice; engine refuses declared rules | **Documents become reviewed proposals** | Commercial tier only |
| LinkedIn | Knowledge graph; **jargon map from wikis** | Certified notebooks | "Assumptions to verify"; explains jargon detected | Wiki search tool | Dataset access lists; **group credentials** |

## What the survey settles

1. **No product enforces asking back in code.**
   - Snowflake, Databricks, Microsoft and Google all steer it with instructions.
   - Microsoft says "There's no guarantee that the LLM will exactly follow instructions", and Google
     says "Table selection isn't a security setting".
   - Neuron's check on the user's words (DG-02.08) is stricter than any of them. Keep it.
2. **Every product puts business terms in a curated layer that a person owns.**
   - This takes the form of synonyms, glossaries and typed expressions (filters, measures).
   - None reads a user's document at question time to decide how to interpret a term.
   - **When a document defines a term, the established route to the data side is a reviewed
     proposal:**
     - WrenAI's `enrich-context` writes "only to reviewable, version-controlled artifacts";
     - LinkedIn stores jargon "from company wiki pages … as a map from jargon to explanation";
     - Databricks and Snowflake suggest additions from usage, which a person approves.
3. **Feedback never changes behaviour on its own.** "Genie does not automatically learn or change
   its behavior in response to feedback." Vanna is the exception: it saves every successful run, and
   the survey treats that as the pattern to avoid.
4. **Verified queries run as written and are marked.** Google, Snowflake and Databricks all do this,
   often with typed parameters. Microsoft checks examples against the schema on save and flags
   conflicting ones.
5. **Letting the model choose governed fields, and the engine write SQL, is the more accurate
   path.** Looker says it can "operate more accurately and deterministically". Snowflake's routing
   mode prefers semantic SQL and counts its fallbacks.
6. **Data access as the caller is the norm among the leaders.** Snowflake, Databricks, Microsoft and
   Google evaluate data access as the user. Amazon (one service role) and LinkedIn (group
   credentials) do not. Neuron's caller-role design matches the leaders, and goes further than
   Databricks, whose compute runs on the author's credential.
7. **Evaluation compares results, holds out what it tests, and tracks regressions.**
   - Snowflake compares results and never lets a query both guide answers and grade them.
   - Databricks keeps benchmarks out of the context.
   - LinkedIn allows several correct answers.
   - Uber ignores run-to-run changes of about 5%.

## What Neuron should take, ranked by fit

Each item names the Neuron component it would change. None is decided: each needs its own story,
and some need an ADR.

1. **Promote document definitions into the Ossie model** (replaces DG-02.10's flag in the long run).
   - A reviewed step turns a handbook definition into a synonym, filter or metric in the semantic
     model. Sources: WrenAI's `enrich-context`, LinkedIn's jargon map, Databricks' knowledge mining
     and Snowflake's query suggestions.
   - DG-04.04 already promotes answers this way.
   - Once a term is promoted, the check on the user's words recognises it, and no document text or
     flag is needed at question time.
2. **Ask back with readings, and answer with assumptions.**
   - Return candidate interpretations in `needs_clarification`. Snowflake's `suggestion` block and
     Uber's editable table list are the models; Neuron's `clarify` term ids could supply them.
   - Put LinkedIn's "assumptions to verify" and Genie's "Understanding the question" in answers.
   - This reduces the cost of a correct ask-back without weakening the check.
3. **Make `query_metric` the default and count fallbacks to `ask`.** This follows Looker and
   Snowflake's routing mode; the fallback count measures gaps in the model.
4. **Check verified queries on save** (DG-01.10, DG-04.04): the schema matches, every literal in the
   question appears in the SQL, and no two queries give one intent different grain (Microsoft).
   Add typed parameters (Google, Databricks).
5. **Stage, publish and roll back the semantic model** (Google's three-context pattern; Microsoft's
   draft and published versions tested on the same questions).
6. **Evaluation:**
   - grade by results;
   - keep sets out of context (Neuron already freezes held-out sets);
   - add an "evaluation note" per case and allow several expected answers (Databricks, LinkedIn);
   - add clear questions to measure over-asking;
   - report regressions.
7. **Security tests suggested by the survey:**
   - activate every role a user has and check the policies still hold (Snowflake's secondary-roles
     default);
   - the model store must not be readable by roles that cannot read the tables (Snowflake's stage
     warning);
   - the audit write is never skipped (Google skips logs under row-level policies);
   - no path to the database bypasses the gateway (WrenAI's `wren query` does).

## Where Neuron already matches or exceeds the field

| Neuron | Strongest comparable design |
| --- | --- |
| Code check on the user's own words (DG-02.08) | None enforced; all prompt-guided |
| Every query as the caller's database role, row-level security, separate gateway process | Snowflake, Microsoft and Google (by role or identity); Databricks for data only |
| Fail closed with a reason code | WrenAI refuses declared-rule breaks and checker failures |
| Frozen held-out sets, Wilson intervals | Snowflake's holdout; Uber's tolerance for noise |
| Retrieved text framed as untrusted | Only Google mentions prompt-injection controls, without detail |
