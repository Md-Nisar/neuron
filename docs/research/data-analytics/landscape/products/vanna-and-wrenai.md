# Open source: Vanna and WrenAI

Product study, 2026-12-11, read from the projects' own READMEs and documentation (16 pages). Part
of the survey indexed in [`README.md`](README.md). Quotes are verbatim.

**Status.** Vanna's repository "was archived by the owner on Mar 29, 2026. It is now read-only". Wren
Engine is archived and merged into WrenAI's `core/`. The engine-path link to "What is MDL" returned an
empty page, so the working path is cited.

## Vanna

1. **Architecture.**
   - Vanna 2.0 is a "user-aware AI agent framework that connects LLMs to your database"
     ([docs][vdocs]). Tools give the agent abilities ("run SQL queries, generate charts").
   - The README's flow: the chat UI sends a question, the server resolves the user and groups, the
     SQL tool applies the user's filters, and a table, chart and summary stream back ([repo][vrepo]).
   - No named LLM steps are documented.
2. **Semantic layer.**
   - There is no model object. "Every successful interaction is saved to Tool Memory", and "The agent
     searches past SQL queries and tool usage patterns" ([docs][vdocs]).
   - In the configuration example, saving to memory is a tool limited to `admin` ([configure][vconf]).
   - "Context Enrichers" add "RAG, memory, or documentation" ([repo][vrepo]).
3. **Ambiguity.** Not documented. Scope comes from tool access groups: "Tools automatically check
   permissions based on user's group memberships".
4. **Documents.** Listed as a context enricher. How documents are used is not documented.
5. **Trust.** "SQL Code Block (By default only shown to "admin" users)". No review step is documented
   before a saved interaction is reused.
6. **Evaluation.** Not documented.
7. **Security.**
   - "Identity flows through system prompts, tool execution, and SQL filtering".
   - "Queries automatically filtered per user permissions". The mechanism is not documented.
   - "Every query tracked per user"; "Per-user quotas via lifecycle hooks".
   - Read-only enforcement, SQL validation and prompt injection are not documented.
8. **Limits.** Archived. Version 2.0 "is a complete rewrite".

## WrenAI

1. **Architecture.**
   - Three services: Wren UI; the AI Service, which "handles retrieval, prompting, SQL generation,
     and result validation"; and Wren AI Core, the engine ([how it works][whow]).
   - Core is a "Rust semantic engine (Apache DataFusion)". It parses SQL, expands the model, injects
     CTEs, runs policy checks and transpiles to the target dialect ([architecture][warch]).
   - The current product is agent-first: `wren memory recall/fetch`, `wren dry-plan` and
     `wren query`. "The agent chooses when to fetch, recall, dry-plan, execute, repair, or ask a
     clarification" ([architecture][warch]).
2. **Semantic layer (MDL).**
   - MDL is "the semantic contract at the center of Wren AI" ([MDL][wmdl]).
   - Objects ([reference][wref]):
     - models (`table_reference` or `ref_sql`, not both);
     - columns (calculated, hidden);
     - relationships ("Only equality conditions are supported");
     - views;
     - cubes with "measures, dimensions, time dimensions, and hierarchies".
   - Business knowledge lives in files: `knowledge/rules/` ("Free-form markdown with business and
     operational guidance") and `knowledge/sql/` ("Confirmed natural-language-to-SQL pairs", "the
     source of truth for memory recall"), plus `glossary/`, `metrics/` and `caveats/` folders.
   - "Business meaning lives in Git": a change "shows up as a readable diff in a pull request"
     ([repo][wrepo]).
3. **Ambiguity.**
   - Left to the agent: "Knowing when the question is underspecified and needs clarification" is
     listed under "Skill orchestration by the agent" ([architecture][warch]).
   - **What the engine enforces is rules:** it "refuses a query that breaks a declared rule before
     it runs" and "names the rule's `id`, so the agent can repair the query and try again". "A
     checker failure also refuses the query; it cannot silently turn enforcement off" ([refine][wref2]).
   - Meanings that no rule checks are listed under `semantics:`. "a host reports the id as
     unverified whenever a query touches one of its models".
4. **Documents.**
   - Documents placed in `raw/` are read by `enrich-context`, which "writes back only to reviewable,
     version-controlled artifacts". Contradictions go to a manual-fix list ([refine][wref2]).
   - The query-time memory covers the model, the rules and the confirmed pairs, not raw documents
     ([architecture][warch]).
   - **Documents reach SQL only after review.**
4b. **Clarifying at authoring time.** In "Grill mode", "the agent walks each gap one question at a
   time", so the data owner is asked once, not each user at every question.
5. **Trust.**
   - The goal is to "fail loudly when the agent guesses" ([correctness][wcorr]).
   - `dry-plan` "expands it into the exact SQL that will run". When a column is wrong, "dry-plan
     returns the available columns".
   - Confirmed pairs are stored by `wren memory store` as files, reviewed through Git.
6. **Evaluation.** "Golden NL-SQL eval workflows in development" ([architecture][warch]).
7. **Security.**
   - "Wren AI strictly adheres to a read-only policy for data" ([security][wsec]).
   - "any column you omit from the model cannot be retrieved through Wren AI" ([reference][wref]).
   - Declared rules are enforced only by the serving hosts: "`wren query` does not" ([refine][wref2]).
   - Row- and column-level security and audit are commercial features ([repo][wrepo]).
8. **Limits.**
   - Relationship handles cannot be traversed in queries, and relationships allow only equality joins.
   - Rule checks "are structural checks".
   - The chat-first "GenBI Classic" product is sunset "with no new features or security fixes".

## What Neuron can borrow

1. **Turn documents into reviewed proposals, not live context.** WrenAI's `enrich-context` is the
   closest existing design to the follow-up idea for DG-02.10. A document's definition ("the Harbour
   team handles referral or phone complaints") becomes a proposed rule or filter in the model, which a
   person reviews, so it never reaches SQL at question time. Its authoring-time "Grill mode" asks the
   owner, once, what each user would otherwise be asked.
2. **Structured refusals that name the rule,** so the agent can repair and retry. Neuron's
   `reason_code` already does this; a rule id would add precision.
3. **Fail closed when a check cannot decide.** Neuron's gateway already does this; WrenAI states it as
   a principle worth keeping in the ADR.
4. **One choke point.** WrenAI's `wren query` bypasses its rules. Every path to Neuron's database is
   through the gateway; keep it that way.
5. **Report "unverified meaning".** When a query touches a meaning nothing checks, say so to the user
   instead of guessing.
6. **Admin-only writes to memory, read for all (Vanna).** Do not copy Vanna's automatic saving of
   every successful run, which has no review.
7. **The semantic model and confirmed pairs as files reviewed in pull requests.** This fits Neuron's
   Ossie model and verified queries.

## Sources

[vrepo]: https://github.com/vanna-ai/vanna
[vdocs]: https://vanna.ai/docs/
[vconf]: https://vanna.ai/docs/configure
[wrepo]: https://github.com/Canner/WrenAI
[wintro]: https://docs.getwren.ai/oss/overview/introduction
[whow]: https://docs.getwren.ai/oss/overview/how_wrenai_works
[wmdl]: https://docs.getwren.ai/oss/concepts/what_is_mdl
[wref]: https://docs.getwren.ai/oss/reference/mdl
[wcorr]: https://docs.getwren.ai/oss/concepts/correctness
[wsec]: https://docs.getwren.ai/oss/concept/security
[wsvc]: https://docs.getwren.ai/oss/concept/wren_ai_service
[wref2]: https://docs.getwren.ai/oss/guides/refine
[wpairs]: https://docs.getwren.ai/oss/guide/knowledge/question-sql-pairs
[winst]: https://docs.getwren.ai/oss/guide/knowledge/instructions
[warch]: https://github.com/Canner/WrenAI/blob/main/docs/core/reference/architecture.md
[weng]: https://github.com/Canner/wren-engine

**Read:**
- All the pages linked above, including the [introduction][wintro], the [AI service][wsvc] page
  (which may be older than the current engine), [question-SQL pairs][wpairs], [instructions][winst]
  and [Wren Engine][weng].

**Not read:**
- Vanna's quick start, migration guide and legacy README.
- WrenAI's reference architecture, operations, CLI, cubes, connections, memory, agent learning,
  migration and telemetry pages, and its `evals/` folder.
