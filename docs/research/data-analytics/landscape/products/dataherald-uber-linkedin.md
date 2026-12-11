# Dataherald (open source), Uber QueryGPT and LinkedIn SQL Bot (in-house)

Product study, 2026-12-11. Part of the survey indexed in [`README.md`](README.md). Quotes are
verbatim. Pinterest's post returned HTTP 403 and is not covered. The LinkedIn paper was read verbatim
to §3.3.4 and in summary after that; claims from the summary are marked.

## Dataherald

1. **Architecture.**
   - A monorepo of "four components under `/services`": engine, enterprise, admin console and Slack
     bot ([repo][dh]).
   - The engine is "a natural language-to-SQL engine built for enterprise-level question answering
     over relational data". Its modules can be swapped: SQL Generator, Vector Store, DB and
     Evaluator ([engine][dhe]).
2. **Semantic layer.**
   - Table and column descriptions "are used by the agents to determine the relevant columns and
     tables".
   - "Database level instructions are passed directly to the engine" (for example "never use this
     column in a where clause").
   - Golden records "can be used either to fine-tune the LLM or to augment the prompts" ([engine][dhe]).
   - A scan stores "low cardinality columns and their values" and three months of query history.
   - "Instructions like these help improve the quality of generate queries more quickly and
     effectively than golden records" ([business context][dhbc]).
3. **Ambiguity.** No ask-back is documented. Answers carry "High Confidence / Medium Confidence / Low
   Confidence", and low-confidence ones show "No response sent, needs validation by data admin"
   ([admin console][dhac]).
4. **Documents.** Not supported. Context is schema, descriptions, golden SQL and instructions.
5. **Trust.** "Verified: Checked by a data admin, query verified, response sent to user". An admin
   can "Mark as Verified", which makes the pair golden SQL ([validate][dhv]).
6. **Evaluation.** An Evaluator module "evaluates accuracy of the generated SQL and assigns a score".
   Requests take an `evaluate` flag.
7. **Security.**
   - Connection data is encrypted in Mongo.
   - Agents see a capped number of rows, 50 by default ("set it to small values to avoid high costs").
   - SQL generation has a timeout.
   - Read-only enforcement, validation and per-user permissions are not documented.
8. **Limits.** "the API may be subject to change at any time"; "low latency mode … with lower
   accuracy".

## Uber QueryGPT

Source: the blog post of 19 September 2024 ([blog][uber]). The figures were not read.

1. **Architecture.**
   - "Every incoming prompt from the user now first runs through an "intent" agent", which maps the
     question to workspaces, "curated collections of SQL samples and tables tailored to specific
     business domains".
   - A Table Agent then picks tables, and "we use an LLM call to prune the irrelevant columns".
   - Generation returns "a SQL Query and an explanation". A "Validation" agent was planned.
2. **Semantic layer.** Workspaces of SQL samples and tables, plus "some custom instructions".
3. **Ambiguity.**
   - A "prompt enhancer" or "prompt expander" rewrites the question.
   - The user confirms tables: "The user would either select the "Looks Good" button or edit the
     existing list". This confirms the choice of tables, not the meaning of terms.
4. **Documents.** None.
5. **Trust.** A chat mode lets users "iterate on the generated query".
6. **Evaluation.**
   - A golden set with "the correct intent, schemas required to answer the question, and the golden
     SQL".
   - Metrics: intent, table overlap, run success, output, and an LLM similarity score.
   - Regressions are tracked over time. "we do not over-index decisions based on ~5% run-to-run
     changes".
7. **Security.** Not discussed.
8. **Limits.**
   - The model invents tables, which "remains an area that we haven't completely solved yet".
   - Large tables use "40-60K tokens".
   - "There is not always one correct answer."

## LinkedIn SQL Bot

Sources: the engineering blog ([blog][li]) and the arXiv paper ([paper][lip]).

1. **Architecture.**
   - "SQL Bot is a multi-agent system built on top of LangChain and LangGraph" ([blog][li]).
   - "We now use intent classification to classify the question and decide how to respond".
   - The paper routes questions to "Query Writer, Data Finder, Query Fixer, Question Answering
     Agent". The Query Writer runs "retrieving context, ranking context, writing a query, and fixing
     the query" ([paper][lip]).
   - Retrieval takes "the top 20 tables via EBR" and then "a LLM re-ranker to select the top 7".
   - Validators run EXPLAIN and existence checks, and a correction agent fixes errors.
2. **Semantic layer.**
   - A knowledge graph from "table schemas, documentation, code repos, historical query logs,
     company jargon, and crowdsourced domain knowledge" ([paper][lip]).
   - "Column type indicates whether a column is a metric, dimension, or attribute".
   - "Jargon is sourced from company wiki pages and stored as a map from jargon to explanation".
   - "We collect domain knowledge from users in SQL Bot's UI" ([blog][li]).
   - Certified tables come from "a dataset certification effort". Example queries come only from
     "notebooks certified by users".
   - Datasets marked deprecated are dropped automatically.
3. **Ambiguity.**
   - "Interactivity allows users to clarify ambiguities". Output carries "assumptions to verify"
     ([paper][lip]).
   - The bot shows "explanations of internal jargon detected in the user's question" ([blog][li]).
   - A guided mode walks the user "through each step".
4. **Documents.** Wiki search is a tool, and wiki examples with human-written descriptions are
   embedded for retrieval ([paper][lip]). Documents reach SQL through retrieved examples and the
   jargon map.
5. **Trust.**
   - Output includes "the generated query with inline comments, along with validation check
     results".
   - Tables are tagged "certified" or "popular".
   - Users give thumbs up or down, and a "Fix with AI" button appears when a query fails. Fixing
     accounts for "80% of our sessions" ([blog][li]).
   - "We use expert human review every 3 months to add accepted answers to our benchmark".
6. **Evaluation.**
   - "133 questions across 10 product areas" ([paper][lip]). "About ~60% of our benchmark questions
     now have multiple answers" ([blog][li]).
   - The LLM judge "returns a score within 1 point of the human score 75% of the time".
   - In the ablation, answers scoring 4 or more rise from 9% with schemas alone to 48% with the full
     knowledge graph. "Most of the improvement is from example queries, table clustering, and
     table/column attributes".
   - Headline: "53% of its responses are correct or close to correct".
7. **Security.**
   - "Each dataset at LinkedIn has its own access control list".
   - The tool may use a group's credentials: "we automatically provide the code necessary to
     leverage the group's credentials" ([blog][li]).
   - Other controls are not described.
8. **Limits.**
   - The benchmark ran without execution feedback: "we do not have data access to run queries"
     ([paper][lip]).
   - Answers can be "overly complicated queries for simple questions".
   - Per the summarised part of the paper, a query planner "lowered recall and quality".

## What Neuron can borrow

1. **A jargon map from documents (LinkedIn).** "Jargon is sourced from company wiki pages and stored
   as a map from jargon to explanation", and the bot explains the jargon it detected in the
   question. This is the closest in-house design to the DG-02.10 problem. Neuron could build the map
   from the handbook through a reviewed step, then have the check on the user's words consult it.
2. **Show "assumptions to verify" with every answer** instead of asking back on every vague term.
3. **Confirm in the open (Uber).** Uber shows the tables it chose and lets the user edit them, rather
   than asking an open question.
4. **Curate by certification:** only certified examples and tables feed the model, and deprecated
   ones drop out.
5. **Multiple valid reference answers**, and a judge checked against people. Neuron's sets assume one
   expected answer per case.
6. **Confidence-gated admin review (Dataherald):** low-confidence answers wait for a person, and
   verified ones become golden SQL.
7. **Fail closed rather than reuse a group's credentials (LinkedIn).** Neuron already runs every
   query under the caller's own role.
8. **Run-to-run noise (Uber).** Uber does not act on changes of about 5%. That matches Neuron's
   Wilson intervals.

## Sources

[dh]: https://github.com/Dataherald/dataherald
[dhe]: https://github.com/Dataherald/dataherald/tree/main/services/engine
[dhbc]: https://dataherald-enterprise.readthedocs.io/en/latest/add-business-context.html
[dhac]: https://dataherald-enterprise.readthedocs.io/en/latest/admin-console-overview.html
[dhv]: https://dataherald-enterprise.readthedocs.io/en/latest/validate-queries.html
[uber]: https://www.uber.com/en-us/blog/query-gpt/
[li]: https://www.linkedin.com/blog/engineering/ai/practical-text-to-sql-for-data-analytics
[lip]: https://arxiv.org/html/2507.14372v1

**Read:**
- The pages linked above.
- Dataherald's docs index, enterprise index, admin processes, golden SQL, add-database pages and the
  `services` folder.

**Failed:**
- Pinterest's Medium post (HTTP 403).

**Not read:**
- Dataherald's API pages and its enterprise, admin-console and Slack bot sources.
- Uber's figures.
