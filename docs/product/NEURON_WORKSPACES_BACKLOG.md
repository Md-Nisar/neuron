# Neuron workspaces backlog (B2C and B2B)

Status: **Draft for owner review**, 2026-12-24. No code, ADR or GitHub issues yet.
Based on the [multi-tenancy research](../research/multi-tenancy/MULTI_TENANCY_RESEARCH.md).

**Goal.** One Neuron serves single users (personal workspace) and companies (company workspace), and no
one can reach another workspace's data.

**Rules.** Adapt proven designs, invent none. Off by default (`APP_WORKSPACES_ENABLED=false`): with it
off, behaviour is unchanged. No company workspace can be created until WS-E02 is done.

IDs, labels and the Definition of Done follow the [RAG backlog](NEURON_RAG_PRODUCT_BACKLOG.md#conventions):
epic `WS-Enn`, story `WS-nn.mm`. Each criterion needs a test that fails without the change. Size: S is
one small PR, M one full PR (under 400 lines), L several PRs.

## Plan

| Epic | Outcome | Starts when |
| --- | --- | --- |
| **WS-E00** Decide | Rules agreed and Keycloak tested | Now |
| **WS-E01** Foundation | Everyone has a personal workspace | ADR accepted |
| **WS-E02** Isolation | All data belongs to a workspace, proven by attack tests | E01 |
| **WS-E03** Companies | Create a company, invite people, share knowledge | **E02 complete** |
| **WS-E04** Limits and lifecycle | Company limits, export, deletion | E03 |
| **WS-E05** Company login (SSO) | Members join through their company's login | A customer asks |
| **WS-E06** Billing | Plans and payments | A customer will pay |

First useful release: E00 to E04.

## Decisions for the owner

| # | Question | Recommendation |
| --- | --- | --- |
| D1 | Where is membership kept? | Neuron's database (changed from the login token; see the research) |
| D2 | Can company admins read members' private chats? | No. A separate, audited compliance feature can come later |
| D3 | Who may create a company workspace? | An operator at first; self-service with billing |
| D4 | What happens when a member is removed? | Access ends on the next request. Shared bases pass to an owner; private data is kept 30 days, then deleted |
| D5 | Store names and emails? | A display name only, for the member list. Invitations are links, so no email is stored or sent |

## WS-E00 Decide

**WS-00.01 ADR: workspaces** (M). As the owner, I want the design recorded, so that code follows agreed rules.
- D1 to D5 answered; ADR 0006's "no tenant" decision and ADR 0014's sharing rules amended.
- Records alternatives rejected: schema per tenant, tenant from the token only, separate deployments.
- Records the licence rule: no code from Dify, Open WebUI or any `ee/` folder.

**WS-00.02 Threat model** (S). As a security reviewer, I want each cross-workspace attack listed.
- Covers forged and stale workspace IDs, role-name clashes, caches, jobs, files, memory, tools, logs and invitations.
- Each threat names its control and the story that tests it.

**WS-00.03 Keycloak spike** (S). As a developer, I want the real `organization` claim, so that E05 rests on evidence.
- Records the claim for zero, one and two organizations from the pinned Keycloak, and whether it has a stable ID.

## WS-E01 Foundation

**WS-01.01 Workspace and member tables** (M). As a developer, I want the tenant model in Postgres.
- `workspaces` (id, kind, name, status) and `workspace_members` (workspace, owner key, role, display name), unique per pair.
- One personal workspace per user; it can never have a second member. Database constraints enforce both.
- The app role is not the table owner, a superuser or `BYPASSRLS`; startup refuses otherwise.

**WS-01.02 Personal workspace at first use** (S). As a single user, I want nothing to change.
- The first request creates it once, even with parallel requests.
- Existing users each get one in the migration, and keep all chats, bases and memories.

**WS-01.03 Workspace check on every request** (M). As a user, I want the server to verify my workspace.
- `X-Workspace-Id` is only a selector; missing means personal.
- Unknown, malformed and foreign IDs give the same 404. Membership is read on each request, never cached.
- The verified workspace and role reach graphs and tools through `AuthorizationContext`, never the prompt or graph state.

## WS-E02 Isolation

**WS-02.01 Chats** (L). As a user, I want chats kept inside their workspace.
- Thread metadata, titles, feedback and run leases carry the workspace; list, read, resume, approve, export and delete all check it.
- One person's chat in workspace A gives 404 from workspace B.

**WS-02.02 Knowledge** (L). As a user, I want documents kept inside their workspace.
- Bases, documents and grants carry the workspace, with RLS. No workspace set means no rows.
- **A role grant matches only inside the base's own workspace**: two companies' `finance` roles share nothing.
- The worker sets the workspace from the document's row, never from the job.
- Search quality and speed are unchanged on the existing retrieval evaluation.

**WS-02.03 Memory, cache and limits** (M). As a user, I want no side leaks.
- Memory namespaces and the query cache include the workspace; a test covers sibling namespaces.

**WS-02.04 Audit events** (S). As an operator, I want each event to name its workspace.
- The server-verified workspace ID is in every event and structured log, never names or content.

**WS-02.05 Unsupported paths fail closed** (S). As a security reviewer, I want no unguarded route.
- Agent Server, the Data Gateway and MCP tools refuse company workspaces.

**WS-02.06 Cross-workspace attack suite** (M). As a security reviewer, I want isolation proven.
- Every `/v1` route and tool is tried with another workspace's IDs; a new route without a case fails the suite.
- Runs through the real app role and pool, reusing one connection for two workspaces.
- Compares tenant tables with RLS status, and fails on a missing policy.

## WS-E03 Companies

**WS-03.01 Create a company workspace** (M). As an operator, I want to create one and name its first owner.
- An audited operator command. The last owner cannot leave or be demoted.

**WS-03.02 Members and roles** (M). As a company admin, I want to manage people.
- Owner: everything. Admin: members and shared bases. Member: use only.
- Nobody can grant a role above their own. Removal applies on the next request, including while a run is active.
- Admins cannot open members' private chats, and a test proves it.

**WS-03.03 Invitations** (M). As a company admin, I want to invite by link.
- Random token, stored hashed, used once, expires in 24 hours, can be revoked.
- Cannot grant Owner. Joining requires login. Attempts are rate limited.

**WS-03.04 Share knowledge with the workspace** (M). As a member, I want to choose who sees a base.
- Only me (default), chosen roles, or everyone in the workspace. Never outside it.

**WS-03.05 Workspace switcher** (M). As a user in both, I want to see and change where I am.
- The current workspace is always visible. Switching clears chat, sources and caches on screen.

**WS-03.06 Members screen** (M). As a company admin, I want to manage people in the web app.
- List, invite, change role and remove, each with a clear error; passes the accessibility checks.

## WS-E04 Limits and lifecycle

**WS-04.01 Company limits** (M). As an operator, I want one company unable to starve others.
- Limits for tokens, storage, documents and active runs per workspace, beside today's user limits; the stricter wins.

**WS-04.02 Usage view** (S). As a company admin, I want to see totals against limits, without anyone's content.

**WS-04.03 Suspend and delete a company** (L). As an owner, I want our data removed for certain.
- Suspension stops new requests at once. Deletion needs an owner, the typed name and a 30-day wait, then removes every row and file.
- A check proves nothing remains except the audit log. Personal workspaces are untouched. Backup expiry is documented.

**WS-04.04 Company export** (M). As an owner, I want shared knowledge and the member list exported. Private chats are excluded.

**WS-04.05 Release check** (M). Threat model re-checked, garak scan and load test run, upgrade and rollback rehearsed, docs updated.

## Later epics (stories written when they start)

- **WS-E05 SSO.** Join through a verified `organization` claim matched on a stable ID; removal through SCIM.
- **WS-E06 Billing.** Stripe customer per workspace; plan features stored locally from Stripe's entitlement
  event, as [Stripe recommends](https://docs.stripe.com/billing/entitlements); signed, repeat-safe webhooks.
  Neuron never handles card data.

## Main risks

| Risk | Answer |
| --- | --- |
| One missed check leaks a company's data | App filter, RLS and the attack suite; no companies before E02 is complete |
| Migration damages existing data | Add columns, backfill, verify, then require them; rehearse on a copy |
| LangGraph owns the checkpoint tables, so RLS there is awkward | App check on metadata, as LangGraph's guide does; ADR decides on RLS |
| No customer yet | Stop after any epic; a separate deployment serves a first customer today |
