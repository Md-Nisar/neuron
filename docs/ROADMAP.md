| Release    | Theme                      | Primary outcome                       |
| ---------- | -------------------------- | ------------------------------------- |
| **v0.1.0** | Functional Agent Runtime   | ✅ Real agent works                    |
| **v0.2.0** | Reliable Agent Runtime     | ✅ Predictable failures + resilience   |
| **v0.3.0** | Stateful + Streaming       | ✅ Conversations + real-time responses |
| **v0.4.0** | Secure Multi-User          | ✅ Authentication + authorization      |
| **v0.5.0** | Evaluation + Observability | ✅ Measure quality + production behavior |
| **v0.6.0** | Production Deployment      | ✅ Released (gate #160 closed 2026-10-29 without a Render deployment or OpenAI run) |
| **v0.7.0** | Extensible Agent Platform  | ✅ Released (tracker #253 closed 2026-10-29 without an OpenAI run) |
| **v0.8.0** | User Application           | ✅ Released (gate #293 closed 2026-10-29; the owner reports the real browser and Keycloak run is done) |
| **v0.9.0** | Production Candidate       | ✅ Released (local reference stack only) |
| **v1.0.0** | Production AI Application  | ✅ Released 2026-11-02 without a production environment ([record](releases/v1.0.0-release-verification.md)) |
| **v1.1.0** | Personal Knowledge         | ✅ Released 2026-11-10 as "Knowledge Engine" without a production environment: private knowledge bases, document upload, cited answers ([record](releases/v1.1.0-release-verification.md), [ADR 0014](decisions/0014-knowledge-engine.md)) |
| **v1.2.0** | Retrieval quality and sharing | ✅ Released 2026-11-13 without a production environment: reranking, role-shared knowledge bases, re-index to a new model, nightly retrieval gate, knowledge load baseline ([record](releases/v1.2.0-release-verification.md)) |
| **v1.3.0** | Web pages | ✅ Released 2026-11-16 without a production environment: web pages as knowledge sources, self-hosted chat model ([record](releases/v1.3.0-release-verification.md)) |
| **v1.4.0** | Questions about tables | ✅ Released 2026-11-17 without a production environment: CSV uploads, stored tables, `find_tables` and `query_table`, the `nemotron-3.5-rerank-8b` reranker ([record](releases/v1.4.0-release-verification.md)) |
| **v1.5.0** | Company workspaces | ✅ Released 2026-12-26 without a production environment: companies with members, invitation links, roles, shared knowledge bases, limits, export and deletion, off by default; security audit fixes ([record](releases/v1.5.0-release-verification.md), [ADR 0023](decisions/0023-workspaces.md)) |

v0.5.0 is designed in [ADR 0007](decisions/0007-evaluation-and-observability.md) and tracked by the issues labelled `v0.5.0`.

v0.6.0 is designed in [ADR 0008](decisions/0008-production-deployment.md) and tracked by the issues labelled `v0.6.0`.

v0.7.0 is designed in [ADR 0009](decisions/0009-extensible-agent-platform.md) and tracked by the issues labelled `v0.7.0` (tracker #253).

v0.8.0 is designed in [ADR 0010](decisions/0010-user-application.md) (Accepted; issue drafts in `docs/releases/v0.8.0-issues.md`). Thread title and feedback storage: [ADR 0011](decisions/0011-thread-metadata-storage.md). The code is merged and the version is 0.8.0, but the release gate is open: nothing ran against a real Keycloak or browser ([record](releases/v0.8.0-release-verification.md)). Tagged as v0.8.0 on 2026-10-28 with the gate deferred.

v0.9.0 is designed in [ADR 0012](decisions/0012-production-candidate.md) (research: `docs/releases/v0.9.0-research.md`; issue drafts: `docs/releases/v0.9.0-issues.md`), Accepted 2026-10-28, and tracked by the issues labelled `v0.9.0` (tracker #338). Everything is measured on a local reference stack; hosted deployment stays after v1.0.0.

v1.0.0 is the v0.9.0 candidate plus fixes, tests and the login theme, with no contract change. The owner released it directly, without the `v1.0.0-rc.N` candidates of ADR 0012 decision 12, because no production environment exists; the load re-run against the v0.9.0 baseline is still to be done ([record](releases/v1.0.0-release-verification.md)).

v1.1.0 ("Personal Knowledge") is designed in [ADR 0014](decisions/0014-knowledge-engine.md), Accepted 2026-11-02. Released 2026-11-10 (tag `v1.1.0`). Scope: RAG-E00 to RAG-E08 in the [RAG backlog](product/NEURON_RAG_PRODUCT_BACKLOG.md); status in the [tracker](product/RAG_IMPLEMENTATION_TRACKER.md). v1.2.0 (RAG-E09, retrieval quality and sharing) was released 2026-11-13 from `97072d8`. v1.3.0 (RAG-E10's web pages and self-hosted chat model, epic #577; ADR 0014 amendment "external sources") was tagged 2026-11-16 from `2b373d3`. v1.4.0 (RAG-11.01, questions about uploaded tables; epic #593; ADR 0014 amendment "tables") was tagged 2026-11-17 from `b8a4e03`. GitHub and MCP sources and the rest of RAG-E11 and RAG-E12 have no release yet.

v1.5.0 ("Company workspaces") is designed in [ADR 0023](decisions/0023-workspaces.md). Scope: WS-E00 to WS-E04 in the [workspaces backlog](product/NEURON_WORKSPACES_BACKLOG.md); how to use it is in the [guide](product_documentation/how-to/company-workspaces.md). It was tagged 2026-12-26 from `b85b6c3`. Company login (WS-E05) and billing (WS-E06) wait for a customer.

## Deferred until after v1.0.0

| Item | What is left | Owner release |
| --- | --- | --- |
| Hosted Render deployment, pipeline, restore and rollback on Render, OpenAI production model, Anthropic live, staging and production runs | Never run; #160 and #253 were closed on 2026-10-29 without them | after v1.0.0 |
| #285 | Forwarding ratings to LangSmith | after v1.0.0 (design check and proposed ADR 0013: the run ID already is the LangSmith run ID) |
| External penetration test | ADR 0012 open question 2 | after v1.0.0 |
| Structured data questions (ADR 0016) | Proof DG-E00 done; gate 2 accepted by owner decision on 2026-11-26 ([record](releases/data-gateway-p0/decision-record.md)). Gates 1 and 3 amended on 2026-12-05 (D32): the gateway (DG-E01) may be built locally against Acme, a simulated organisation; its first release waits for the hosted deployment (`docs/product/NEURON_DATA_GATEWAY_BACKLOG.md`). Built (DG-E01, DG-E03, DG-E04) and gate 1's B8 met under D38 on 2026-12-08; no hosted deployment is planned (D43), so it stays off and experimental. Connecting each workspace's own database is accepted and not started (ADR 0024, epic DG-E05) | built; not released (D43) |
