# Snowflake: Cortex Analyst, semantic views and Cortex Agents

Product study, 2026-12-11, read from Snowflake's own documentation (14 pages). Part of the survey
indexed in [`README.md`](README.md). Quotes are verbatim; page text is the vendor's own claim.

**Coverage.** The engineering blog returned HTTP 403 and was not read. The last part of the
semantic-view YAML spec was read only in summary. Pages named but not read are listed at the end.
Snowflake now recommends Cortex Agents over calling Cortex Analyst directly; both are covered.

## 1. Architecture

- **Cortex Analyst** is a REST API that "generates a SQL query for the given question using a
  semantic model or semantic view" ([rest-api][rest]).
- **Semantic views** "are schema-level objects that define business concepts, metrics, and
  relationships" ([analyst][analyst]).
- **Cortex Agents** orchestrate tools: Cortex Analyst "Generates SQL queries over your structured
  data from natural language, using a semantic view", and Cortex Search "Retrieves information
  from your unstructured data" ([agents][agents]).
- **Flow.** Streaming status events are `interpreting_question`, `generating_sql`,
  `validating_sql`, `generating_suggestions`, `done` ([rest-api][rest]). No finer pipeline is
  published. Named LLM steps: question categorization, SQL generation, suggestions. No correction
  loop is documented. Answers open with "We interpreted your question as …".
- **Models.** "Cortex Analyst selects models in the following order of preference", by what the
  role may use (Claude Sonnet, GPT 4.1, Arctic Text2SQL, Mistral, Llama) ([analyst][analyst]).
- **Routing mode (preview)** "prioritizes semantic SQL and falls back to standard SQL only when
  needed"; it "only results in semantic SQL for about 10% of queries" ([routing][routing]).
- **Execution.** Snowflake "generates the SQL against the physical tables directly"
  ([overview][overview]); "This SQL query is then executed in your Snowflake virtual warehouse".
- **Multi-turn.** The client sends the history; "The full history is processed for each new
  query" and models "do not store state between requests" ([analyst][analyst]).

## 2. Semantic layer

From the YAML spec ([spec][spec]):

- `tables` (`base_table`, `primary_key`, `unique_keys`, `synonyms`, `description`).
- `dimensions` and `time_dimensions` (`expr`, `synonyms`, `description`, `data_type`, `is_enum`,
  `sample_values`, `labels`, and `cortex_search_service` to resolve values through search).
- `facts`, with `public_access` or `private_access`.
- `metrics`, including view-level derived metrics, with `non_additive_dimensions` and
  `using_relationships` (which join path).
- `relationships` (including `asof` and `range`; cardinality "automatically inferred").
- `variables`, `verified_queries`, `custom_instructions`, `module_custom_instructions`, `tags`,
  `max_staleness`, and `execute_as` (`CALLER` or `OWNER`, default `OWNER`).

Other points:

- **No glossary object.** Business terms are `synonyms`, which "Must be unique across all synonyms
  in this semantic model".
- **Validation rules** ([rules][rules]): "No circular relationships", "No self-references", and "A
  metric that is not a derived metric must use an aggregate function".
- **Authoring:** a wizard (Autopilot, which can import YAML, Tableau or Power BI), Semantic Studio,
  `CREATE SEMANTIC VIEW`, or YAML.
- **Review:** verified queries carry `verified_at` and `verified_by` (free text). No version history
  or approval workflow was found.

## 3. Ambiguity and clarification

- When the question "was ambiguous and Cortex Analyst could not return a SQL statement", the
  answer carries a `suggestion` block of questions it "can generate SQL for" ([rest-api][rest]).
  This is a response type of its own, not free text.
- `question_categorization` instructions can mark a question `UNCLEAR` and ask for a missing
  detail, or "Reject all questions asking about users" ([custom instructions][ci]).
- An assumption can be written as an instruction: "If no date filter is provided, apply a filter
  for the last year."
- These are natural-language instructions; nothing says they are enforced in code.
- Agents "can disambiguate a vague question" and may ask back after weighing tool results
  ([agents][agents]).

## 4. Documents and data

- Agents "generate SQL over structured data using Cortex Analyst semantic views and use Cortex
  Search to retrieve insights from unstructured sources, then reason over the combined results"
  ([agents][agents]).
- Inside Analyst, search reaches SQL only through `cortex_search_service` on a dimension, which
  resolves filter values. Whether document text can shape SQL beyond that was not confirmed.
- "Analytical search" (preview) combines search with SQL over documents. Its page was not read.

## 5. Trust and verification

- **Verified queries:** "Cortex Analyst then leverages relevant SQL queries from the repository
  when answering similar questions" ([vqr][vqr]). The response names the verified query used in
  `confidence.verified_query_used` ([rest-api][rest]).
- **Feedback:** `POST …/analyst/feedback` with `positive` and an optional message. Snowsight
  suggests new verified queries "based on user behavior" for a person to review. That page was not
  read.
- "the accuracy of the LLM responses or the citations provided is not guaranteed. You should
  review all answers" ([agents][agents]).

## 6. Evaluation

From [evaluations][eval]:

- **Method:** "Evaluations measure accuracy by executing the SQL generated by Cortex Analyst and
  comparing the results against your verified queries". Results are compared, not SQL text.
- **Held out:** "A verified query can either guide Cortex Analyst at runtime or be used as
  evaluation ground truth, but not both at the same time." Queries under test are removed from a
  temporary copy of the view.
- **Regressions:** tracked as "verified queries that were previously answered correctly but are now
  failing".
- **Pinned judge:** the judge model is pinned per metric version (`v1` to `v3`), and runs vary.
- **Improve:** "Improve" "analyzes the evaluation failures and automatically suggests changes to
  your semantic view".
- **Limits:** one view per run, no multi-turn runs, "No auto-generated evaluation datasets".

## 7. Security and governance

- "Cortex Analyst fully integrates with Snowflake's role-based access control (RBAC) policies"
  ([analyst][analyst]).
- "Row access policies and masking policies on the underlying tables are evaluated against those
  roles" ([setup][setup]). By default all secondary roles are active: "every role granted to the
  user is active for the agent's queries". Snowflake recommends `IS_ROLE_IN_SESSION` over
  `CURRENT_ROLE`.
- **Stage risk:** "any role with access to the stage can access the semantic models on that stage
  even if the role doesn't have access to the tables" ([analyst][analyst]).
- **Data and providers:** "Cortex Analyst does not train on Customer Data". For Snowflake-hosted
  Mistral and Meta models, no data "leaves Snowflake's governance boundary". The pages read do not
  say the same for the Anthropic and OpenAI models now listed.
- **Audit:** events go to `AI_OBSERVABILITY_EVENTS`. Unredacted content needs its own privilege
  ([monitor][monitor]).
- **Limits:** Agents allow 1,000 requests per minute per account. An orchestration budget can be
  set. Analyst is charged per message.
- **Not stated:** read-only enforcement and prompt-injection handling. `validating_sql` exists, but
  its checks are not documented.

## 8. Stated limits

- "Cortex Analyst doesn't have access to results from previous SQL queries".
- It is "limited to answering questions that can be resolved with SQL".
- For long conversations, "reset the conversation".
- Routing mode reaches semantic SQL for only about 10% of queries; "expand the semantic view to
  reduce fallbacks".
- "Invalid or inaccurate queries can negatively impact" accuracy ([vqr][vqr]).

## 9. What Neuron can borrow

1. **Hold out a verified query while it is scored.** Neuron's verified queries (DG-01.10) could be
   both runtime examples and a regression set, never both at once for the same query. Compare
   results, not SQL text.
2. **Track regressions:** report queries that used to pass and now fail.
3. **Clarification as its own response type** with suggested questions that can be answered.
   Neuron's `needs_clarification` already has the shape; suggestions could come from `clarify`'s
   term ids.
4. **Synonyms unique across the model.** If the Ossie model's synonyms are unique, the code check
   on the user's words and the SQL writer read one list.
5. **Metric-first with a counted fallback**, as in routing mode. Neuron's `query_metric` is the
   metric path and `ask` the fallback; counting fallbacks shows coverage gaps.
6. **Encode `non_additive_dimensions` and the join path on metrics** to avoid double counting.
7. **Check the role set, not one role.** Snowflake's default of activating every granted role is a
   risk worth an explicit test in Neuron's gateway.
8. **Model store access must not bypass table access** (Snowflake's stage warning).
9. **Feedback proposes and a person approves**, as Neuron's DG-04.04 promotion already does.

## Sources

[analyst]: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst
[overview]: https://docs.snowflake.com/en/user-guide/views-semantic/overview
[vqr]: https://docs.snowflake.com/en/user-guide/views-semantic/verified-query-repository
[ci]: https://docs.snowflake.com/en/user-guide/views-semantic/custom-instructions
[agents]: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents
[spec]: https://docs.snowflake.com/en/user-guide/views-semantic/semantic-view-yaml-spec
[rest]: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/rest-api
[eval]: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst-evaluations
[routing]: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/cortex-analyst-routing-mode
[rules]: https://docs.snowflake.com/en/user-guide/views-semantic/validation-rules
[setup]: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-setup
[monitor]: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-monitor

**Read:**
- [Cortex Analyst][analyst], [semantic views overview][overview], [verified query
  repository][vqr], [custom instructions][ci], [Cortex Agents][agents], [YAML spec][spec],
  [REST API][rest], [evaluations][eval], [routing mode][routing], [validation rules][rules],
  [agents setup][setup], [agents monitoring][monitor], and
  [improving accuracy](https://docs.snowflake.com/en/user-guide/views-semantic/improving-accuracy).

**Not read:**
- Search integration, verified-query suggestions, analyst optimization, admin observability,
  suggested questions, semantic-view SQL and querying, Semantic Studio, agent evaluations,
  inaccessible-tool handling, and the Cortex Search pages.
- The engineering blog (HTTP 403).
