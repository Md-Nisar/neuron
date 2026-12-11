# Google: Looker Conversational Analytics, BigQuery data agents and the Conversational Analytics API

Product study, 2026-12-11, read from Google Cloud's own documentation (15 pages and one blog post).
Part of the survey indexed in [`README.md`](README.md). Quotes are verbatim; page text is the
vendor's own claim. The BigQuery "create data agents" page was read verbatim to about 60% and in
summary after that.

## 1. Architecture

- Three surfaces share one design:
  - BigQuery conversational analytics runs SQL over tables, views and functions.
  - Looker Conversational Analytics queries Explores and is "grounded in the Looker semantic
    modeling layer" ([Looker overview][lk]).
  - The Conversational Analytics API wraps "data agents" for BigQuery, Looker and databases
    ([API overview][api]).
- **Looker's flow** ([Looker overview][lk]):
  1. Fetch the Explore schema.
  2. Identify fields from the LookML `label`, `description` and `type`.
  3. Resolve values by sampling up to 100 values and by fuzzy search.
  4. **Choose fields, filters, sorts and limits rather than writing SQL:** "Instead of querying
     your database directly, Conversational Analytics determines which fields, filters, sorts, and
     limits should be used". Looker then composes the SQL. "Since the agent isn't writing the whole
     SQL query, it doesn't need to 'understand' the data and can operate more accurately and
     deterministically."
  5. Summarise with Gemini, run Python, or draw a chart.
- **Retries:** the API "may automatically retry the operation by generating a corrected query", at
  most three times, and never after a permission error ([limits][lim]).
- **Agent versus direct chat:** without an agent, the API "interprets your question without the
  context and processing instructions that a data agent offers" ([BigQuery][bq]).
- **Stateful mode** is "recommended for better accuracy" ([key concepts][kc]).

## 2. Semantic layer

- **BigQuery agents** ([authored context][acbq], [system instructions][si], [create][create]):
  - tables and columns with `description`, `synonyms` and `tags`;
  - example queries, which can take parameters (`{name}` in the question, `@name` in the SQL, with
    types);
  - user-defined functions with descriptions;
  - relationships (`relationship_type`, `join_type`, `left_column`, `right_column`);
  - a glossary of `term`, `description` and `synonyms`, which is per agent or imported from the
    catalog's business glossary, where it applies globally;
  - free-text instructions.
  - Limits: "at most 100 knowledge sources to an agent".
- **Looker:**
  - LookML `label`, `description`, `synonyms` and `hidden` ("Conversational Analytics ignores any
    fields that use the hidden parameter"), plus `allowed_value` and suggestion settings for value
    lookup.
  - Instructions, a glossary, and verified queries whose answer is an Explore URL.
  - Up to five Explores per agent. Google recommends "no more than 30 to 50 question-and-query
    pairs" ([Looker context][aclk]).
- **Versions:** `stagingContext`, `publishedContext` and `lastPublishedContext`. "You can revert
  back to the old agent as needed by updating `publishedContext` to `lastPublishedContext`"
  ([system instructions][si]). "The total size of a data agent can't exceed 1.9 MB" ([limits][lim]).
- **Authoring:** Gemini suggests descriptions and verified queries, and the author accepts or
  rejects them ([create][create]). There is no approval workflow beyond that.

## 3. Ambiguity and clarification

- The agent "may need to sample the data to see which field contains 'NY' or ask a clarifying
  question" ([Looker overview][lk]). No switch controls this.
- **Defaults as instructions:** "set default behaviors for ambiguity", for example "If no
  `date_created` is provided, filter to the last 6 months" ([Looker best practices][lkbp]).
- **Scope is not security:** "Table selection isn't a security setting" ([limits][lim]).
- **What the user sees:** Looker's "Show thinking" displays "its reasoning steps, generated Looker
  queries, and underlying data tables" ([Looker agents][lkda]). The API returns citations that "link
  specific parts of the response text to your provided context sources" ([key concepts][kc]).
- **Unsupported questions** (forecasting, advanced statistics) are stated as limits. There is no
  refusal mechanism.

## 4. Documents and data

- BigQuery: "You can also ask questions about data located in objects such as PDFs". The mechanism
  is not described ([BigQuery][bq]).
- Column values can be matched by embeddings. `AI.SEARCH` is used only on tables with embeddings
  enabled.
- Gemini Enterprise queries "both structured databases and unstructured documents" ([blog][blog]).
  How the two are combined is not described.

## 5. Trust and verification

- **Verified queries run as written:** "the agent invokes the query exactly as written", and
  "Matches are always marked as verified" ([create][create]). Matching is semantic, and the response
  carries a `matched_query` object ([authored context][acbq]).
- **Priority:** verified queries ("Deterministic SQL that executes when it matches a user prompt")
  come first, then the glossary, then instructions ([BigQuery][bq]).
- **Feedback:** Looker's "Good response" and "Bad response". Conversations can be logged to a
  BigQuery table ([logging][log]). No path from feedback to a verified query is documented.

## 6. Evaluation

No benchmark or evaluation tool was found. Google documents only a preview pane, staging before
publishing, logs and usage dashboards.

## 7. Security and governance

- **Identity:**
  - "Agents act on your behalf and use your permissions" ([create][create]).
  - For databases: "Data agents access the data using the credential of the user who is
    interacting with the data agent" ([limits][lim]).
  - Looker keeps its "existing row-level and column-level access controls" ([blog][blog]).
- **Read-only:** "It can't perform write operations and can't run DML queries", and "It can only
  access the knowledge sources that you explicitly select" ([BigQuery][bq]).
- **Sharing:** sharing an agent "does not also grant that user access to the Explore" ([Looker
  agents][lkda]).
- **Prompt injection:** "includes security controls to help mitigate risks such as prompt
  injection", with no detail ([security][sec]).
- **Limits** ([limits][lim]):
  - 500 GB processed per BigQuery query;
  - 5,000 rows per Looker query through the API (the Looker overview says 50,000);
  - results truncated at 3,000,000 bytes;
  - 8,192 output tokens.
- **Audit:** jobs carry `ca-bq-job: true` and the agent id. Logs are skipped silently for tables
  with row-level policies or masking ([logging][log]).
- **Data to the model:** Looker processes "Data in transit and machine learning (ML) … using a
  global service".

## 8. Stated limits

- "Broadly scoped agents can have instructional conflicts, ambiguous outputs, and inconsistent
  performance" ([BigQuery][bq]).
- "Querying large amounts of data can cause reduced reasoning accuracy".
- Looker instructions "can become 'stale'".
- Verified queries do not support custom fields or pivots.
- "validate all output from Gemini … before you use it".

## 9. What Neuron can borrow

1. **The model picks governed identifiers, and the engine writes SQL.** Looker's design is the
   strongest outside support for Neuron's `query_metric` path, where the model names a metric,
   filters and grain, and the gateway renders the SQL. Prefer it to free SQL wherever the Ossie model
   covers the question.
2. **Verified queries run exactly as written and are marked verified,** with a parameterised form.
   This matches Neuron's verified queries and `certified` trust.
3. **Priority order:** verified query, then glossary, then instructions.
4. **Staging, published and last-published context with one-step rollback** for the Ossie model and
   verified queries.
5. **Ambiguity defaults belong in code.** Google writes defaults ("last 6 months") as instructions.
   Neuron can apply declared defaults in the gateway and report them as assumptions.
6. **Make the audit write a hard dependency.** Google skips logs under row-level policies; Neuron's
   audit should never be best-effort.
7. **Caps on bytes, rows, output size and retries,** with no retry after a permission error.

## Sources

[api]: https://docs.cloud.google.com/gemini/docs/conversational-analytics-api/overview
[aclk]: https://docs.cloud.google.com/gemini/docs/conversational-analytics-api/data-agent-authored-context-looker
[acbq]: https://docs.cloud.google.com/gemini/docs/conversational-analytics-api/data-agent-authored-context-bq
[bq]: https://docs.cloud.google.com/bigquery/docs/conversational-analytics
[lk]: https://docs.cloud.google.com/looker/docs/conversational-analytics-overview
[blog]: https://cloud.google.com/blog/products/business-intelligence/integrating-looker-and-gemini-enterprise
[kc]: https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/key-concepts.md.txt
[sec]: https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/security-privacy-compliance.md.txt
[lim]: https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/known-limitations.md.txt
[si]: https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/data-agent-system-instructions.md.txt
[log]: https://docs.cloud.google.com/gemini/data-agents/conversational-analytics-api/log-conversations.md.txt
[lkda]: https://docs.cloud.google.com/looker/docs/conversational-analytics-looker-data-agents.md.txt
[lkbp]: https://docs.cloud.google.com/looker/docs/conversational-analytics-looker-best-practices.md.txt
[create]: https://docs.cloud.google.com/bigquery/docs/create-data-agents.md.txt

**Read:**
- All the pages linked above, and the Cloud BI blog index.

**Failed:**
- The old Looker data-agents URL (404 after its redirect); its text version was read instead.

**Not read:**
- Integration patterns, state, access control, encryption keys, residency and audit-logging pages.
- Looker setup, rollout, Advanced Analytics and dashboard agents.
- The LookML-in-catalog and Q3 2026 blog posts.
