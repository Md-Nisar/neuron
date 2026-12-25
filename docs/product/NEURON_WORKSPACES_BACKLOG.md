# Neuron workspaces backlog (B2C and B2B)

Status: **WS-E00 to WS-E04 built, not released**, 2026-12-25. The owner approved D1 to D5 and left the remaining design choices
to the implementer. Progress is in the GitHub issues (label `workspaces`).
Based on the [multi-tenancy research](../research/multi-tenancy/MULTI_TENANCY_RESEARCH.md). Design:
[ADR 0023](../decisions/0023-workspaces.md) and its [threat model](../security/threat-model-workspaces.md).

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
| **WS-E00** ([#901](https://github.com/Md-Nisar/neuron/issues/901)) Decide | Rules agreed and Keycloak tested | Now |
| **WS-E01** ([#905](https://github.com/Md-Nisar/neuron/issues/905)) Foundation | Companies, members and a verified workspace per request | ADR accepted |
| **WS-E02** ([#912](https://github.com/Md-Nisar/neuron/issues/912)) Isolation | All data belongs to a workspace, proven by attack tests | E01 |
| **WS-E03** ([#919](https://github.com/Md-Nisar/neuron/issues/919)) Companies | Create a company, invite people, share knowledge | **E02 complete** |
| **WS-E04** ([#925](https://github.com/Md-Nisar/neuron/issues/925)) Limits and lifecycle | Company limits, export, deletion | E03 |
| **WS-E05** Company login (SSO) | Members join through their company's login | A customer asks |
| **WS-E06** Billing | Plans and payments | A customer will pay |

First useful release: E00 to E04.

## Owner decisions (approved 2026-12-24)

| # | Question | Decision |
| --- | --- | --- |
| D1 | Where is membership kept? | Neuron's database (changed from the login token; see the research) |
| D2 | Can company admins read members' private chats? | No. A separate, audited compliance feature can come later |
| D3 | Who may create a company workspace? | An operator at first; self-service with billing |
| D4 | What happens when a member is removed? | Access ends on the next request. Shared bases pass to an owner; private data is kept 30 days, then deleted |
| D5 | Store names and emails? | A display name only, for the member list. Invitations are links, so no email is stored or sent |

## WS-E00 Decide

**WS-00.01 ADR: workspaces** (M). *Done (#926); the owner has not yet reviewed the text.* As the owner, I want the design recorded, so that code follows agreed rules.
- D1 to D5 answered; ADR 0006's "no tenant" decision and ADR 0014's sharing rules amended.
- Records alternatives rejected: schema per tenant, tenant from the token only, separate deployments.
- Records the licence rule: no code from Dify, Open WebUI or any `ee/` folder.

**WS-00.02 Threat model** (S). *Done (#926); the owner has not yet reviewed the text.* As a security reviewer, I want each cross-workspace attack listed.
- Covers forged and stale workspace IDs, role-name clashes, caches, jobs, files, memory, tools, logs and invitations.
- Each threat names its control and the story that tests it.

**WS-00.03 Keycloak spike** (S). *Done: [`KEYCLOAK_ORGANIZATION_CLAIM.md`](../research/multi-tenancy/KEYCLOAK_ORGANIZATION_CLAIM.md).* As a developer, I want the real `organization` claim, so that E05 rests on evidence.
- Records the claim for zero, one and two organizations from the pinned Keycloak, and whether it has a stable ID.

## WS-E01 Foundation

**WS-01.01 Workspace and member tables** (M). As a developer, I want companies and members in Postgres.
- `workspaces` (id, name, status) and `workspace_members` (workspace, owner key, member key, role, display name, removed at), one row per pair.
- Database constraints refuse an unknown role, status or malformed key. The app role gets only the rights it needs.

**WS-01.02 Member key and setting** (M). As a single user, I want nothing to change.
- `APP_WORKSPACES_ENABLED` (default off) needs Postgres and JWT login; the database role check then runs in every environment.
- The personal key is byte-identical to today's. The member key uses its own derived secret and differs for each person and company.
- Identity key rotation is refused while a company exists.

**WS-01.03 Workspace check on every request** (M). As a user, I want the server to verify my workspace.
- `X-Workspace-Id` is only a selector; missing means personal. CORS allows the header.
- Unknown, malformed, suspended and foreign IDs give the same 404, as does any ID with the feature off.
- Membership is read on each request, never cached. A database error refuses the request.
- Services take one required caller object with the workspace and both keys; none falls back to the personal key.
- The verified workspace and role reach graphs and tools through `AuthorizationContext`, never the prompt or graph state.

## WS-E02 Isolation

**WS-02.01 Private data uses the member key** (M). As a user, I want chats and memories kept inside their workspace.
- Every use of the owner key takes it from the verified workspace: threads, titles, feedback, approvals, memory, limits, export and erase.
- One person's chat or memory in company A gives 404 or nothing from company B and from personal.
- Request rate limits and transfer slots still count per person.

**WS-02.02 Knowledge bases carry the company** (L). As a user, I want documents kept inside their workspace.
- `bases.workspace_id` is filtered in every query and repeated by RLS; with nothing set, no company base is visible.
- **A role grant matches only inside the base's own workspace**: two companies' `finance` roles share nothing.
- Until the first company exists, sharing by role works as before.
- In a company, `/v1/me` erase keeps bases shared with others and uploads to them (ADR 0023 decision 10).
- Setup and startup refuse `bases` without RLS or with any other policy.
- Cleanup, purge, re-index and blob checks are each tested with company bases present and lose nothing.
- Search quality and speed are unchanged on the existing retrieval evaluation.

**WS-02.03 Tools re-check membership** (S). As a company, I want removal to stop a run's tools.
- Knowledge and memory tools refuse once the member is removed, even in a run that started before.

**WS-02.04 Audit events** (S). As an operator, I want each event to name its workspace.
- The server-verified workspace ID is in every event and structured log, never names or content.

**WS-02.05 Unsupported paths fail closed** (S). As a security reviewer, I want no unguarded route.
- Agent Server, the Data Gateway and MCP tools refuse company workspaces.

**WS-02.06 Cross-workspace attack suite** (M). As a security reviewer, I want isolation proven.
- Every `/v1` route and tool is tried with another workspace's IDs; a new route or tool without a case fails the suite.
- Runs through the real app role and pool, reusing one connection for two workspaces.

## WS-E03 Companies

**WS-03.01 Create a company workspace** (M). As an operator, I want to create one and name its first owner.
- An audited operator command, which also lists role grants on personal bases that will stop working. The last owner cannot leave or be demoted.

**WS-03.02 Members and roles** (M). As a company admin, I want to manage people.
- Owner: everything. Admin: members and shared bases. Member: use only.
- Nobody can grant a role above their own. Removal applies on the next request and follows the ADR's table for what the member leaves.
- Admins cannot open members' private chats, and a test proves it.

**WS-03.03 Invitations** (M). As a company admin, I want to invite by link.
- Random token, stored hashed, used once, expires in 24 hours, can be revoked.
- Dies when its sender is removed or demoted; never changes an existing member's role.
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
| One missed check leaks a company's data | Member key, filters, RLS on bases and the attack suite; no companies before E02 is complete |
| Migration damages existing data | Only new tables and one nullable column; nothing is rewritten |
| No customer yet | Stop after any epic; a separate deployment serves a first customer today |
