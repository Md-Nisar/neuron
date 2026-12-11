# Terms defined in documents, and when a data agent should ask back

Research for DG-02.10, 2026-12-11. It surveys how vendors and open-source projects handle a question
whose terms are defined outside the database. In DG-02.09 (D11), "debt or credit management" was
defined in the user's own policy manual, yet the gateway's check on the user's own words (DG-02.08)
asked the user back.

**Method and limits.** This note comes from web searches of vendor documentation, engineering blogs
and papers. Most findings come from search summaries of those pages, not full reads. Vendor
accuracy claims are the vendors' own and are not checked here. Product names and features change
quickly, so check the linked page before relying on a detail.

## The problem in one line

A data agent must ask back when a question is ambiguous. It must not ask back when the ambiguity
is resolved somewhere it can see, and here that place is a document, not the schema.

## What reputed products do

| Product | Where business definitions live | How ambiguity is decided | Documents and data in one answer |
| --- | --- | --- | --- |
| Snowflake Cortex Analyst / Cortex Agents | Semantic model or view (synonyms, descriptions, verified queries) and custom instructions | A question-categorization step labels questions such as ambiguous. Only unambiguous, SQL-answerable questions are answered. Authors write `question_categorization` instructions that say when to ask back, kept separate from SQL-generation instructions. | Cortex Agents route between Cortex Search (documents) and Cortex Analyst (SQL), then reason over both results under the account's governance. |
| Databricks AI/BI Genie | Space "knowledge store": table and column descriptions, synonyms mapping business terms to columns, SQL expressions for metrics and filters, example SQL | Genie may ask a clarifying question when it cannot answer confidently. Databricks advises example SQL for common ambiguous prompts and plain-text instructions only as a last resort. Community posts note that clarification instructions guide Genie but do not enforce it. | Genie works on tables. Combining documents is left to an outer agent. |
| Microsoft Fabric data agent / Power BI Copilot | Agent and data-source instructions that define terms and acronyms. Power BI "Prep data for AI": AI data schema, AI instructions, verified answers, linguistic-schema synonyms. | The instructions carry the definitions. Fabric's evaluation SDK checks example queries for conflicts with the instructions. | The Fabric data agent does not read unstructured files (.pdf, .docx, .txt). |
| Google Looker Conversational Analytics / BigQuery data agents | LookML model, system instructions with a glossary section, golden queries; BigQuery agent glossary terms with synonyms, importable from the catalog's business glossary | Golden queries "significantly reduce ambiguity". The agent may sample data or ask a clarifying question. | Not part of the data agent. |
| Amazon Bedrock Knowledge Bases (structured) | Schema metadata from the query engine (Redshift) | Not documented in what we found. `GenerateQuery` returns SQL without running it. | Separate knowledge bases for unstructured data. |

## What open-source projects and in-house systems do

- **Vanna** (open source): "training" adds documentation on business terminology, schema and
  question-SQL pairs to a vector store. At query time, retrieval puts the relevant definitions into
  the SQL prompt. The documents are made part of the SQL writer's context.
- **WrenAI** (open source): a semantic layer plus question-SQL pairs so similar questions get
  consistent SQL. We found no documented clarification feature.
- **Dataherald** (open source, May 2024): database-level business-context instructions, injected
  into prompts by relevance, plus validated question-SQL pairs ("golden SQL").
- **Uber QueryGPT** (in-house): an intent agent maps the question to a business-domain workspace,
  which narrows retrieval. A table agent shows the chosen tables for the user to confirm or edit.
  That confirmation is a form of asking back, scoped to table choice.
- **LinkedIn SQL Bot** (in-house): a knowledge graph built from schemas, documentation, query logs,
  company jargon and domain knowledge crowdsourced from users. LinkedIn reports that example queries
  gave the largest accuracy gain.

## What research says

- **AMBROSIA** (Saparina and Lapata, NeurIPS 2024) is a benchmark of ambiguous questions: scope,
  attachment and vagueness, over 846 databases. Even strong LLMs struggle to notice ambiguity and
  give its readings. Its unambiguous items measure the opposite failure: flagging ambiguity that is
  not there.
- **Disambiguate first, parse later** (Saparina and Lapata) writes out every reading of the question
  in plain words, then parses each one. This is an alternative to asking back.
- **PRACTIQ** builds conversations with ambiguous and unanswerable questions. For some ambiguous
  questions, the reference answer covers several readings instead of asking back.
- **AmbiSQL** detects ambiguous phrases and asks targeted multiple-choice questions, which the user
  may skip. **Expected information gain** methods pick the one clarifying question that most
  narrows the space of likely SQL.
- **CLARITY** extends the setting to several turns and to users whose clarifications are only
  partly helpful.

## Patterns, and where Neuron stands

1. **Curated definitions in the data layer.** Every major vendor puts business terms where the SQL
   writer and the ambiguity check can both read them: synonyms, glossary, instructions and verified
   or golden queries. An author or data owner maintains them. Neuron's equivalent is the Ossie model
   and verified queries (DG-01.08, DG-01.10, DG-04.04 promotion).
2. **Retrieval of definitions at question time.** Vanna, Dataherald and LinkedIn retrieve
   documentation into the SQL prompt. This is the design we did not choose for DG-02.10 ("send the
   passages to the check"). It is the most precise option, but it sends document text to the data
   engine's provider.
3. **An orchestrator above two tools.** Snowflake Cortex Agents splits work the way Neuron does: a
   search tool and a SQL tool under one agent. As far as the documentation shows, the clarification
   decision stays in the SQL tool's own categorization, which is driven by its semantic model, not by
   what the document search found.
4. **Ask-back is guidance, not a guarantee.** Genie's and Cortex Analyst's clarification behaviour
   is configured through instructions, and Databricks' own community says it is not enforced.
   Neuron's DG-02.08 check is code: a refusal the model cannot argue past. That is stricter than the
   products surveyed.

DG-02.10 (the owner's choice) sits between patterns 2 and 3. Like an orchestrator, it lets the
agent's document search inform the data side, but it sends only one bit (`passages_found`), never
text. Its accepted cost is that any search with a hit relaxes ask-backs, whether or not the passage
defines the term. No product we found documents exactly this mechanism.

## Ideas for later work (not decided)

- **Promote a document's definition into the data layer.** This is the vendor pattern (synonyms or
  glossary), done the way DG-04.04 promotes a reviewed answer into a verified query: the data owner
  reviews a term found in a document and adds it to the Ossie model as a synonym or filter. The
  check on the user's words would then see it, and no document text goes to the engine at question
  time.
- **Measure over-clarification separately.** Following AMBROSIA's split, keep clear questions in
  each held-out set, so a change like DG-02.10 is judged on both errors: answering vague questions,
  and asking back on clear ones.
- **Offer readings instead of a bare ask-back.** As in AmbiSQL, PRACTIQ and the interpretation-first
  work, give the user the candidate meanings of the term (for example from `clarify`, which already
  holds term ids) to pick from.

## Sources

- Snowflake: [Custom instructions in Cortex Analyst](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/custom-instructions), [Semantic View Editor](https://docs.snowflake.com/user-guide/views-semantic/editor), [Cortex Analyst behind the scenes](https://snowflake.com/engineering-blog/snowflake-cortex-analyst-behind-the-scenes), [Cortex Agents](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents), [Cortex Agents: unified data intelligence](https://www.snowflake.com/en/blog/engineering/cortex-agents-unified-data-intelligence/)
- Databricks: [Genie best practices](https://docs.databricks.com/aws/en/genie/best-practices), [Talk to Genie](https://docs.databricks.com/aws/en/genie/talk-to-genie), [Knowledge store](https://docs.databricks.com/en/genie/knowledge-store), [Community: can Genie ask clarifying questions](https://community.databricks.com/t5/generative-ai/can-genie-ask-clarifying-questions/m-p/125575)
- Microsoft: [Fabric data agent concepts](https://learn.microsoft.com/en-us/fabric/data-science/concept-data-agent), [Data agent configurations](https://learn.microsoft.com/fabric/data-science/data-agent-configurations), [Data agent example queries](https://learn.microsoft.com/en-us/fabric/data-science/data-agent-example-queries), [Prepare data for AI in Power BI](https://learn.microsoft.com/power-bi/create-reports/copilot-prepare-data-ai), [Verified answers](https://learn.microsoft.com/en-gb/power-bi/create-reports/copilot-prepare-data-ai-verified-answers)
- Google: [Data agent context for Looker sources](https://docs.cloud.google.com/gemini/docs/conversational-analytics-api/data-agent-authored-context-looker), [BigQuery conversational analytics](https://docs.cloud.google.com/bigquery/docs/conversational-analytics?hl=ca)
- AWS: [Bedrock Knowledge Bases structured data retrieval](https://aws.amazon.com/about-aws/whats-new/2024/12/amazon-bedrock-knowledge-bases-structured-data-retrieval), [Generate a query for structured data](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-generate-query.html)
- Open source: [Vanna on PyPI](https://pypi.org/project/vanna/), [WrenAI question-SQL pairs](https://wrenai.readme.io/reference/knowledgesql_pairs), [Dataherald: add business context](https://dataherald-enterprise.readthedocs.io/en/latest/add-business-context.html), [Dataherald on the LangChain blog](https://blog.langchain.com/dataherald)
- In-house: [Uber QueryGPT](https://www.uber.com/en-us/blog/query-gpt/), [LinkedIn: Text-to-SQL for Enterprise Data Analytics](https://arxiv.org/abs/2507.14372v1), [LinkedIn at Trino Summit 2024](https://trino.io/assets/blog/trino-summit-2024/trino-summit-2024-linkedin-ai.pdf)
- Research: [AMBROSIA](https://arxiv.org/abs/2406.19073), [Disambiguate first, parse later](https://arxiv.org/html/2502.18448v2), [PRACTIQ](https://arxiv.org/html/2410.11076v1), [AmbiSQL](https://arxiv.org/html/2508.15276v1), [Interactive text-to-SQL via expected information gain](https://arxiv.org/html/2507.06467)
