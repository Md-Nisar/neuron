# Amazon: Bedrock Knowledge Bases (structured data) and Quick Sight Topics

Product study, 2026-12-11, read from AWS's own documentation. Part of the survey indexed in
[`README.md`](README.md). Quotes are verbatim; page text is the vendor's own claim.

**Coverage.** About half the planned pages were unreadable: several Quick Sight Topic subpages
served a generic "What is AWS Quick?" page, the Bedrock test page returned only its title, and an
AWS News Blog post was cut short. Claims marked *unverified* rest on pages not read.

## 1. Architecture

- Bedrock Knowledge Bases "can convert user queries into language that is suitable for extracting
  data from supported structured data stores" ([build-structured][b1]). Entry points: `Retrieve`,
  `RetrieveAndGenerate`, and `GenerateQuery`, which "converts natural language queries into SQL
  queries" and can be used "independently and insert[ed] into your workflow" ([b1]).
- Query engine: "Amazon Redshift as the query engine" ([prereq][b3]); stores are Redshift
  (provisioned or serverless) or the Glue Data Catalog ([create][b4]); at launch, Redshift and
  SageMaker Lakehouse ([what's new][b6]).
- No routing, categorization or correction steps are documented; only `RetrieveAndGenerate`
  summarizes. Models are chosen by "cross-Region inference" ([generate-query][b2]).
- The semantic layer is the knowledge base's *generation context* (below), passed to the SQL
  writer. In Quick Sight, "A Topic … is the multi-dataset semantic layer" ([topics][q1]).

## 2. Semantic layer

- Generation context ([create][b4]): `tables[]` (`name`, `description`, `inclusion`,
  `columns[]` with the same) and `curatedQueries[]` of `naturalLanguage` and `sql`. "The
  generation context is non-deterministic and is only intended for improving model accuracy."
  No review workflow or versioning is described; schema changes need a sync ([sync][b5]).
- Quick Sight Topics ([topics][q1]): "up to 12 datasets" with join keys; "custom instructions
  that guide the AI engine on cross-dataset logic, disambiguation rules, and business
  definitions"; datasets enriched with "column descriptions, synonyms, semantic types, and custom
  instructions". Older Topics are now "legacy Topics".

## 3. Ambiguity and clarification

Not documented for Bedrock: the context is applied as "a best effort attempt" ([create][b4]).
Quick Sight's "disambiguation rules" are instructions, so prompt-guided; whether it asks back is
*unverified*.

## 4. Documents and data

Knowledge Bases cover "structured and unstructured data sources" ([what's new][b6]), and Quick
Index grounds answers in documents ([how it works][q3]). How search and SQL combine in one answer
is not documented in the pages read.

## 5. Trust and verification

`GenerateQuery` returns the SQL ([generate-query][b2]). "The accuracy of a generated SQL query can
vary"; "Evaluate the generated queries to ensure that they suit your use case" ([b2]). No verified
answers, badges or feedback loop found.

## 6. Evaluation

Not found in the pages read.

## 7. Security and governance

- "Executing arbitrary SQL queries can be a security risk"; AWS recommends "restricted roles,
  read-only databases, and sandboxing", and "Don't grant `CREATE`, `UPDATE`, or `DELETE` access"
  ([prereq][b3]).
- Identity: the knowledge base queries as **its own service role** (IAM, database user or
  Secrets Manager), not as the end user ([b3]). No per-user row-level security is documented.
- "Inclusions and exclusions aren't a substitute for guardrails" ([create][b4]).
- Limits: `executionTimeoutSeconds` ([b4]); "only 10 retrieved results are used when generating
  the response"; `GenerateQuery` quota "2 requests per second"; prompts and results "might move
  outside of this Region" ([b2]).
- Quick: "automated abuse detection" ([gen BI][q2]). Prompt injection and audit: not found.

## 8. Stated limits

Accuracy varies; "Queries must be written in English"; non-deterministic context; re-sync on
schema change; cross-Region movement of prompts ([b2], [b4], [b5]).

## 9. What Neuron can borrow

1. **SQL generation as a separate, callable step** whose output the caller can inspect, as
   Neuron's gateway receives SQL rather than trusting it.
2. **Scope is enforced, not prompted.** AWS itself says inclusions "aren't a substitute for
   guardrails": Neuron's code checks are the right place.
3. **Curated NL→SQL pairs in the context**, like Neuron's verified queries.
4. **Timeouts, row caps and rate quotas** at the gateway.
5. **Identity is where Neuron goes further:** AWS runs as one service role; Neuron runs as the
   caller's role under row-level security. Keep it.

## URLs read

[b1]: https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-build-structured.html
[b2]: https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-generate-query.html
[b3]: https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-prereq-structured.html
[b4]: https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-structured-create.html
[b5]: https://docs.aws.amazon.com/bedrock/latest/userguide/kb-data-source-structured-sync-ingest.html
[b6]: https://aws.amazon.com/about-aws/whats-new/2024/12/amazon-bedrock-knowledge-bases-structured-data-retrieval
[q1]: https://docs.aws.amazon.com/quicksight/latest/user/quicksight-q-topics.html
[q2]: https://docs.aws.amazon.com/quicksight/latest/user/quicksight-gen-bi.html
[q3]: https://docs.aws.amazon.com/quicksight/latest/user/topics-how-it-works.html

- [build-structured][b1], [generate-query][b2], [prereq][b3], [create][b4], [sync][b5],
  [what's new][b6] (Dec 2024), [Quick Sight Topics][q1], [Quick generative BI][q2],
  [Quick how it works][q3] (served the generic page; one quote only).
- Failed or empty: Bedrock `kb-test-retrieve-generate-structured`; Quick Topic subpages
  (custom instructions, evaluate and enrich, chat, sharing); AWS ML blog search.
