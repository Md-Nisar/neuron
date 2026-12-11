# Microsoft: Fabric data agent and Power BI Copilot ("Prep data for AI")

Product study, 2026-12-11, read from Microsoft Learn (16 pages, all read in full). Part of the
survey indexed in [`README.md`](README.md). Quotes are verbatim; page text is the vendor's own claim.

## 1. Architecture

- "The Fabric data agent applies Azure OpenAI Assistant APIs and behaves like an agent"
  ([concept][concept]). Tools: NL2SQL, NL2DAX, NL2KQL and Microsoft Graph ([create][create]).
- A *runtime* "determines the agent's core components: the orchestration, planning, and routing
  logic, along with the built-in query-generation tools" ([runtime][runtime]). There is a GA
  runtime and a preview runtime.
- **Flow:**
  1. "The system first uses the credentials of the user to access the schema of the data source"
     ([create][create]).
  2. A prompt is built from the question, the schema, examples and instructions.
  3. The agent "rephrases the question for clarity and structure" and picks a tool. Routing uses
     "the description, schema, and example queries" ([context][context]).
  4. The tool generates a query and "performs validation to ensure the query is correctly formed"
     ([concept][concept]).
  5. The query runs, and steps and code are shown.
- No correction loop or separate summarizer is documented. "You can't change the LLM that the Fabric
  data agent uses."

## 2. Semantic layer

**Fabric data agent** ([context][context], [best practices][bp]):

| Object | Scope | Notes |
| --- | --- | --- |
| Schema selection | per source | "Select only the objects that the data agent needs" |
| Agent instructions | agent | Up to 15,000 characters; sections Objective, Data sources, Key terminology, Response guidelines |
| Data source instructions | per source | Sent every time the source is queried |
| Data source description | per source | Used for routing |
| Schema object descriptions | SQL sources | Inherited from the source; editing one detaches it ([descriptions][desc]) |
| Example queries | per source | Up to 100; the "top four" are retrieved; not for semantic models |
| Topics | per SQL source | "large, topic-based instructions to NL2SQL", up to 1 million characters ([topics][topics]) |

- **Glossary and synonyms:** there is no synonym or glossary object. Terms go in instructions.
- **Versions:** publishing makes "a read-only version" to share ([sharing][sharing]). Git and
  deployment pipelines are supported. No review workflow is documented.

**Power BI** ([prep][prep], [instructions][pbii], [verified][pbiv]):

- **AI instructions:** "limited to 10,000 characters".
- **AI data schema:** a selection of fields.
- **Verified answers:** "250 verified answers per model", "15 trigger prompts per verified answer".
  Verified answers have no Git or deployment-pipeline support.
- **"Approved for Copilot":** a flag on the model.

## 3. Ambiguity and clarification

- **Fabric:** no ask-back mechanism is documented. Out-of-scope work is stated plainly: it "doesn't
  perform advanced analytics, machine learning, or causal inference". Rules follow a precedence
  order, "Organizational intent", "Role-based intent", "Developer intent", "User intent", where
  "higher-precedence layers override lower ones" ([concept][concept]).
- **Power BI:** prompt-guided only. Example instruction: "When a user asks about product sales,
  always ask for clarification on location". But "the LLM only interprets them. There's no
  guarantee that the LLM will exactly follow instructions" ([instructions][pbii]).
- **What the user sees:** "The agent presents both the result and the intermediate steps". Power BI
  shows "How Copilot arrived at this", including the filters applied.

## 4. Documents and data

"The Fabric data agent doesn't support unstructured data, such as .pdf, .docx, or .txt files"
([concept][concept]). No document search tool exists, so documents never reach SQL.

## 5. Trust and verification

- **Examples are checked before use:** "The system validates each example query against the schema
  … The system doesn't send queries that don't pass validation" ([examples][examples]).
- **Power BI verified answers:**
  - Matching: "Copilot first checks for an exact or semantically similar match to any trigger phrase".
    Rewording is allowed, but "Adding, removing, or swapping out fields" is not.
  - They show a verified checkmark.
  - They are not a security control: "Row-level security (RLS) and object-level security (OLS)
    aren't fully supported as security features for verified answers" ([verified][pbiv]).
- **Feedback:** folded into the draft by hand. No approver role is documented.

## 6. Evaluation

- **Python SDK (preview):** `evaluate_data_agent` grades answers as "correct, incorrect, or unclear"
  with an LLM judge. A custom `critic_prompt` takes `{query}`, `{expected_answer}` and
  `{actual_answer}` ([evaluate][evaluate]).
- **Example checks:** `evaluate_few_shots` scores each example on "Clarity", "Relatedness" and
  "Mapping". Mapping checks "whether all literals in the natural language question appear in the
  SQL query". The same tooling flags examples with the same intent that use different tables,
  aggregation or granularity ([validate][validate]).
- **Draft against published:** "You can seamlessly switch between the published and draft versions,
  testing the same set of queries on both" ([sharing][sharing]).
- No accuracy figures are published.

## 7. Security and governance

- **Identity:** "Fabric data agents access underlying data sources by using the requesting user's
  identity and permissions" ([sharing][sharing]). The agent "honors all user permissions …
  including Row-Level Security (RLS) and Column-Level Security (CLS)".
- **Sharing:** "Configuring or sharing a data agent doesn't grant access to its underlying data
  sources" ([concept][concept]).
- **Read-only:** "The Fabric data agent strictly enforces read-only access". How is not stated.
- **Policy conflicts:** "attempts to bypass read-only behavior or access out-of-scope sources" make
  "the agent refuses or redirects the request" ([create][create]). No prompt-injection page exists.
- **Data to the provider:** "Data sent to Azure OpenAI can be processed outside your capacity's
  geographic region" ([tenant][tenant]). Outbound access protection "does not apply to the Azure
  OpenAI connection" ([outbound][outbound]).
- **Limits and audit:** "capped at a maximum of 25 rows and 25 columns"; the preview runtime allows
  up to 1,000 rows. History is kept "up to 28 days". Purview provides audit and DLP.

## 8. Stated limits

- Read-only ("doesn't generate … queries that create, update, or delete data").
- English only.
- "previous chat history can influence subsequent responses".
- Power BI: "AI behavior is nondeterministic"; "End users can't see the AI instructions"; "Q&A
  experiences are going away in February 2027".

## 9. What Neuron can borrow

1. **Check examples on save, including a literal-mapping check.** Every literal in a verified
   query's question should appear in its SQL. Neuron's verified queries (DG-01.10) and DG-04.04
   promotion could run this check.
2. **Detect conflicting verified queries:** the same intent answered with different tables or
   grain.
3. **Split context into always-sent rules and retrieved topics.** This keeps a large glossary out of
   every prompt.
4. **Draft and published versions of the semantic model,** with the same questions run against
   both.
5. **Verified answers are never a security control.** Neuron already runs every query under the
   caller's role; keep verified queries on that path.
6. **A rule precedence order** (organization, role, developer, user) explains why a user prompt
   cannot override scope.
7. **No documents in the SQL agent.** Microsoft keeps documents out entirely; Neuron's separate
   search tool goes further than Fabric does.

## Sources

[concept]: https://learn.microsoft.com/en-us/fabric/data-science/concept-data-agent
[context]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-context
[create]: https://learn.microsoft.com/en-us/fabric/data-science/how-to-create-data-agent
[examples]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-example-queries
[evaluate]: https://learn.microsoft.com/en-us/fabric/data-science/evaluate-data-agent
[sharing]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-sharing
[prep]: https://learn.microsoft.com/power-bi/create-reports/copilot-prepare-data-ai
[pbiv]: https://learn.microsoft.com/en-gb/power-bi/create-reports/copilot-prepare-data-ai-verified-answers
[pbii]: https://learn.microsoft.com/power-bi/create-reports/copilot-prepare-data-ai-instructions
[bp]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-configuration-best-practices
[validate]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-validate-example-queries
[runtime]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-runtime
[topics]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-topics
[tenant]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-tenant-settings
[outbound]: https://learn.microsoft.com/en-us/fabric/security/workspace-outbound-access-protection-data-agent
[desc]: https://learn.microsoft.com/en-us/fabric/data-science/data-agent-schema-object-descriptions

**Read:** all 16 pages linked above.

**Not read:**
- Purview governance and the Fabric SDK reference.
- The SQL-source, ontology-source, semantic-model best-practices and iterative-development pages.
- The standalone Power BI Copilot chat page.
- The Copilot Studio and Foundry integration pages.
