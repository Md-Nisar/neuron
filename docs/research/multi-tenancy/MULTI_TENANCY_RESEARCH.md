# Multi-tenancy for B2C and B2B: research

Status: **Draft for owner review**, 2026-12-24. Nothing here is decided until an ADR says so.
The plan built on it is [`NEURON_WORKSPACES_BACKLOG.md`](../../product/NEURON_WORKSPACES_BACKLOG.md).

Question: how do established products serve single users and companies on one platform, and which
of their designs should Neuron adapt? Owner's rule: **adapt a proven design, do not invent one.**

## Answer in short

1. **Everyone works in a workspace.** A person gets a personal one automatically; a company gets a
   shared one. LangSmith, Dify and Basejump all do this, so B2C and B2B share one code path.
2. **Adapt three open designs.** Langfuse for membership, roles and invitations; Basejump for the
   personal/team flag and Postgres row-level security (RLS); Dify's three sharing levels as a
   product idea only, because its licence forbids using its code for multi-tenant service.
3. **Shared tables with a tenant column, checked twice:** in each query and again by RLS.
4. **Login proves who you are; Neuron's own table says which workspaces you belong to.** The request
   only *selects* a workspace, and membership is checked every time.
5. **Billing comes last**, using Stripe rather than our own engine.

## What open-source AI platforms do

| Platform | Tenant | Membership and roles | Isolation found | Licence | Use for Neuron |
| --- | --- | --- | --- | --- | --- |
| [Langfuse](https://raw.githubusercontent.com/langfuse/langfuse/main/packages/shared/prisma/schema.prisma) | Organization, then Project | `organization_memberships`, unique on (org, user); [Owner, Admin, Member, Viewer, None](https://langfuse.com/docs/administration/rbac); one invitation per (email, org); nobody can assign a role above their own | `org_id`/`project_id` columns; no RLS in the schema | [MIT outside `ee/`](https://raw.githubusercontent.com/langfuse/langfuse/main/LICENSE) | **Main model** for members, roles, invitations |
| [Basejump](https://github.com/usebasejump/basejump/tree/main/supabase/migrations) | `accounts` with a `personal_account` flag | `account_user`, key (user, account); owner or member; invitation tokens valid 24 hours | **Postgres RLS** through one role-check function | MIT (repo page); README says **unmaintained** | **Pattern** for personal/team, RLS and billing tables; not a dependency |
| [Dify](https://raw.githubusercontent.com/langgenius/dify/main/api/models/account.py) | Tenant = workspace, created at sign-up | `tenant_account_joins`, unique on (tenant, account); owner, admin, editor, normal, dataset operator | `tenant_id` columns, no RLS in the models read | [Modified Apache 2.0](https://raw.githubusercontent.com/langgenius/dify/main/LICENSE): "you may not use the Dify source code to operate a multi-tenant environment" | **Ideas only, copy no code.** Datasets shared with only me, some members, or everyone |
| [Onyx](https://raw.githubusercontent.com/onyx-dot-app/onyx/main/backend/onyx/db/engine/sql_engine.py) | One Postgres schema per tenant, across shards | Mapping table in a catalog database | Schema per tenant | [MIT, but tenant provisioning is in `ee/`](https://raw.githubusercontent.com/onyx-dot-app/onyx/main/LICENSE), which needs a paid licence in production | Not chosen: migrations run once per tenant, heavy with one tenant per B2C user |
| [Open WebUI](https://docs.openwebui.com/features/authentication-access/) | None found: users, groups, roles | Admin, user, pending | Per-resource access | [Custom, with a branding clause](https://raw.githubusercontent.com/open-webui/open-webui/main/LICENSE) | No tenant design to adapt |
| [LibreChat](https://www.librechat.ai/docs/configuration/access_control) | A tenant-scoped mode is mentioned, not explained | Roles and groups | Not found | MIT | Not enough evidence |

RAGFlow was checked, but its data model could not be read, so nothing is claimed about it.

**Licence rule for Neuron (Apache-2.0).** Reimplement patterns in our own Python and SQL. If MIT code
is ever copied, keep its copyright notice in `NOTICE`. Never copy from Dify, Open WebUI or an `ee/` folder.
This is an engineering reading of the licences, not legal advice.

## What large products do

| Product | Lesson |
| --- | --- |
| [LangSmith](https://docs.langchain.com/langsmith/administration-overview) | A personal organization is created at first login and cannot invite anyone; shared ones can. The closest match to our need. |
| [GitHub](https://docs.github.com/en/get-started/learning-about-github/types-of-github-accounts) | You sign in as a person, never as an organization. It advises [at least two owners](https://docs.github.com/en/organizations/managing-peoples-access-to-your-organization-with-roles/roles-in-an-organization). |
| [Notion](https://www.notion.com/blog/sharding-postgres-at-notion) | Everything belongs to one workspace, whose ID is the partition key. Regrets: not sharding earlier, and not using a combined primary key. |
| [Slack](https://slack.engineering/unified-grid-how-we-re-architected-slack-for-our-largest-customers/) | Workspace-only assumptions became costly when big customers needed many workspaces: potentially every API and permission check was affected. |
| [Clerk](https://clerk.com/changelog/2025-08-22-personal-accounts-disabled) | Personal accounts are off by default for new B2B apps, so make them a setting. |
| [OpenAI](https://help.openai.com/articles/12289294) | A global admin does not automatically get access to every workspace. |
| [OpenAI Enterprise](https://help.openai.com/en/articles/9261474-openai-compliance-platform-for-enterprise-customers) | Conversation content *can* be read for compliance, through a separate permission that only a workspace owner grants. |
| Notion, [on removal](https://www.notion.com/help/add-members-admins-guests-and-groups) | A removed member loses access at once. |

## Isolation: what the guidance says

| Model | Isolation | Cost | Fit |
| --- | --- | --- | --- |
| Server per tenant | High | High | A customer with its own keys or compliance boundary: a separate Neuron deployment, possible today |
| Database or schema per tenant | Medium | Medium | Fewer, larger tenants |
| **Shared tables + tenant ID** | Low without RLS | Lowest | Many small tenants, including B2C |

Source: [Microsoft on Postgres multitenancy](https://learn.microsoft.com/en-us/azure/architecture/guide/multitenant/service/postgresql).
B2C makes a tenant of every user, which is why shared tables fit; RLS makes up for the weak isolation.

Rules to adopt:

- **Being logged in is not isolation.** "A user could be authenticated and authorized, and still
  access the resources of another tenant" ([AWS](https://docs.aws.amazon.com/whitepapers/latest/saas-architecture-fundamentals/tenant-isolation.html)).
- **A client-sent tenant ID is only a selector.** Check it against verified identity and current
  membership; answer 404 for another tenant's object; fail closed without a tenant
  ([OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)).
- **RLS has holes.** Superusers, `BYPASSRLS` roles and normally the table owner skip it, and unique
  and foreign key checks ignore it ([PostgreSQL](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)).
- **Set the tenant per transaction** (`SET LOCAL`), or a pooled connection can carry it to the next caller.
- **Cover caches, jobs, files, logs and rate limits,** not only tables (OWASP).
- **Test through the real role and pool,** and compare the list of tenant tables with RLS status (OWASP).

### AI-specific points

- **Vector search.** pgvector suggests list partitioning or separate tables for tenant isolation, as a
  shared index lets one tenant affect another's recall and speed ([README](https://github.com/pgvector/pgvector)).
  Neuron already filters before ranking and scans small sets exactly, so measure before partitioning.
- **LangGraph** has no tenant concept; its [auth guide](https://docs.langchain.com/langsmith/resource-auth)
  scopes threads by metadata, as Neuron does with `owner`.
- **LangGraph store.** [CVE-2026-71433](https://github.com/langchain-ai/langgraph/security/advisories/GHSA-47pj-3jcm-6whg)
  let a scoped search match sibling namespaces. It is fixed in 3.1.1, and CVE-2026-115883 in 3.1.3.
  **Neuron locks 3.3.0, so it has both fixes.** Keep the namespace depth fixed and test for siblings.
- **Agent tools leak too.** In 2025 Asana's MCP server exposed data across organizations, potentially
  affecting about 1,000 customers ([Pomerium](https://www.pomerium.com/blog/asanas-ai-connector-leak-exposed-sensitive-data-across-organizations-what-it-means-for-mcp-security)).
  The source gives no confirmed root cause.

## Where Neuron stands (checked at `a685896`)

**Already right:** identity from verified tokens only; ownership checks that answer 404; the app's
database role is separate from the migrator that owns the tables; `SET LOCAL`-style scoping and RLS on
chunks, embeddings and document tables; random file names; a query cache scoped by owner.

**Gaps:**

| Area | Today | Needed |
| --- | --- | --- |
| Tenant | None; the owner key is a hash of (issuer, subject) | Workspaces and memberships |
| Threads (LangGraph checkpoints) | `owner` in metadata | `workspace` beside it |
| Titles, feedback, run leases, token ledger | Keyed by owner | Workspace column |
| Knowledge bases, documents, grants | Owner or role; no RLS on these three | Workspace column and RLS |
| **Role sharing** | A role name is global | Match only inside the base's workspace. **The main leak risk if two companies shared today.** |
| Memory | Namespace `(root, owner)` | Include the workspace |
| Audit log | Actor only | Workspace in each event |
| Limits | Per user | Also per workspace |
| Agent Server path | Owner filter | Personal workspace only at first |
| Data Gateway, MCP servers | Deployment-wide | Off in company workspaces until designed |

## Recommended design

```text
login token ──> who (issuer, subject) ─┐
X-Workspace-Id ──> which one? ─────────┴─> membership check ──> workspace + role
                                           (every request)         │
                             app query filter + RLS + limits + audit <─┘
```

| Topic | Choice | Adapted from |
| --- | --- | --- |
| Tenant | `workspaces`, kind `personal` or `company` | Basejump, LangSmith |
| Members | `workspace_members`, one row per (workspace, user) | Langfuse, Dify |
| Roles | Owner, Admin, Member at first | Langfuse, reduced |
| Selection | `X-Workspace-Id`; none means personal | LangSmith's `X-Tenant-Id` for service keys; OWASP rule |
| Invitations | One-time link, stored hashed, expires in 24 hours | Basejump, OWASP |
| Knowledge sharing | Only me, chosen roles, whole workspace | Dify's idea |
| Isolation | Tenant column, app filter and RLS | Basejump, OWASP, Neuron's own `kb_scope` policy |

**Changed since the first proposal.** The company was to come from the login token. Langfuse, Dify and
Basejump keep membership in the app's database instead. That works with any OIDC provider, needs nothing
special for B2C, and removes a member on the next request rather than when a token expires. A
company's own login system (SSO) can add members later through the
[`organization` claim](https://www.keycloak.org/2026/04/org-groups).

**Changed again by the security review.** [ADR 0023](../../decisions/0023-workspaces.md) keeps this product
design but stores less: a personal workspace has no row (as in Clerk), and a person has a separate key in each
company, so only knowledge bases need a workspace column. Where the table above differs, the ADR wins.

## Limits of this research

- Several sources could not be read: Keycloak's chapter on organization claims, AWS's RLS article and
  its pool-isolation page. Story WS-00.03 tests Keycloak directly instead.
- For Langfuse and Dify the schemas were read, not every query, so their filtering is not verified.
- What happens to a removed member's private chats was not clearly documented by any AI product read.
- Pages were read through a summarising reader. Recheck licence text before copying any code.
