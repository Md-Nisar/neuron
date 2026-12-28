# ADR 0023: Workspaces for single users and companies

## Status

Accepted (2026-12-24, #926). The owner approved the direction and decisions D1 to D5 of the
[workspaces backlog](../product/NEURON_WORKSPACES_BACKLOG.md) and left the remaining choices to the
implementer. **The owner has not yet reviewed this text.** Released in v1.5.0
(WS-E01 to WS-E04), off by default; WS-E05 and WS-E06 wait for a customer. Amends ADR 0006 and ADR 0014 (see "Amendments").

> **Amended by [ADR 0024](0024-standing-instructions.md)** (accepted 2026-12-28). A company will have an instructions text that shapes its members' answers and is part of its export and deletion. Not built yet.

## Context

Neuron isolates one user from another. The owner wants it to serve single users (B2C) and companies
(B2B) on one deployment, by adapting designs that already work. ADR 0006 left tenants out until a
product requirement and an ADR existed; this is that ADR.

Without tenants, two companies on one deployment would clash today: a base shared with the role
`finance` is open to every holder of a role with that name.

The evidence is in the [research](../research/multi-tenancy/MULTI_TENANCY_RESEARCH.md). Threats and
their controls are in the [threat model](../security/threat-model-workspaces.md).

## Decision

### 1. Personal or company

A user is always in one workspace: their personal one, or a company they belong to. The personal
workspace is simply "no company selected": it has no row and no ID, like Clerk's
personal accounts, which exist beside organizations. **Data written before this ADR is personal as it
stands, and single users need no migration.** Companies are rows in `neuron_workspaces` with a random ID.

### 2. The token says who; Neuron's database says where

`neuron_workspace_members` holds one row per company and user: the user's owner key, their member key
(decision 4), a role, a display name they enter, and when they were removed. As in Langfuse and Dify, membership is in the app's
database, not the token. It works with any OIDC provider, and removal does not wait for a token to
expire. No email address or password is stored.

### 3. The request selects, the server decides

`X-Workspace-Id` selects a company; without it, the request is personal. The one `/v1` route dependency
checks membership in the database on every request and caches nothing. An unknown, malformed, suspended
or foreign ID gives the same `404`, as does any ID while the feature is off, so a stale client can never
save company work as personal. If the check cannot run, the request fails.

The verified workspace travels in `AuthorizationContext`, like the owner key. It is never a tool argument,
and never comes from the prompt or graph state.

### 4. One person, a separate key in each company

Neuron files private data under an owner key, `HMAC(iss, sub)`. Inside a company the key is instead a
**member key**, `HMAC(iss, sub, workspace ID)`. To the rest of the code it is another user. GitHub's
managed accounts, and OpenAI's separate personal and work accounts, divide people the same way.

Everything already filed by owner key is then separate without a schema change: threads, titles, feedback,
memories, run leases, token use, quotas, idempotency keys, the query cache, export and erase. Opening a
company chat from the personal workspace, or from another company, fails the ownership check that exists
today. This also covers LangGraph's own tables, where row-level security (RLS) is not practical.

- **It has its own secret**, derived from `APP_IDENTITY_HASH_KEY` with a separate label, as the IP key is, so no
  login subject can be made to look like a member key.
- **It cannot be forgotten.** The route dependency returns one caller object holding the workspace, the data key
  and the person key, and services take that instead of the bare login. There is no default to the personal key.
- **It stays on the member's row after removal**, because it cannot be computed again without the person's login.
  The row goes only when their private data has been deleted.
- **The person's own key** still counts request rate limits and upload and download slots, so joining companies does
  not raise them. Audit events name the data key and the workspace.

### 5. Knowledge bases carry the company

Bases can be shared, so they need more than a key. `knowledge.bases` gets a nullable `workspace_id`:

- Every query that finds bases (`allowed_kbs` and the rest) filters on the selected workspace.
- RLS on `bases` repeats it: a row is visible if it is personal, or its company equals `neuron.workspace_id`, set for
  one transaction only. With nothing set, no company base is visible. Personal bases keep today's owner and grant filters.
- Documents, chunks, embeddings and tables are reached only through an allowed base. Their columns, the `kb_scope`
  policy and the search function stay as they are.
- The worker role, and only it (`TO` that role), gets an all-rows policy on `bases`. Its purge, reconcile and re-index jobs
  compare *all* bases and would go wrong if some were hidden. The role's name is configurable, so setup writes this
  policy with the grants. Each such job is tested with company data.
- Setup and startup check that `bases` has RLS on, exactly these policies, and an owner the app role is not part of.
- The app role must not own the tables or bypass RLS. `persistence/roles.py` checks this at startup in production
  only; with companies on, it runs in every environment.

### 6. Three roles

| Role | May |
| --- | --- |
| Owner | Everything, including deleting the company and naming owners |
| Admin | Manage members and invitations, and administer bases shared with the workspace |
| Member | Use the workspace, and own private chats and bases |

Nobody can grant a role above their own, and the last owner cannot leave or be demoted. A workspace role
never adds a token permission: **both must allow an action.**

### 7. Private means private from admins too

Owners and admins cannot read members' chats, memories or unshared bases. They see member names, roles
and usage totals. A compliance export would need its own ADR, an audited permission and notice to members.

### 8. Sharing stays inside the workspace

A base is shared with nobody (the default), with chosen roles, or with everyone in its workspace. A role
grant counts only for members of the base's own workspace, and `APP_KNOWLEDGE_SHARING_ROLES` still applies.

Today's role sharing between users has no company to live in. It works exactly as now until the first
company exists. From then on a role grant on a personal base gives nobody access, because role names could clash
between companies, and such a base takes no new role. The command that creates the first company lists the grants that will stop and asks to confirm.

Whoever administers a base may share it with everyone: its owner, a role with an `admin` grant, and once it is
shared, the company's owners and admins.

Sharing with everyone is a column on `bases`, not a new kind of grant, whose allowed values a running older version
still relies on.

### 9. Joining and leaving

- **Creating a company** is an operator command until billing exists.
- **Invitations** are links with a random token, stored hashed, used once, valid 24 hours and revocable.
  They can grant Admin or Member, never Owner. Whoever holds a link and can sign in may join, so the
  admin must send it privately. Neuron sends no email.
- **An invitation is only as good as its sender.** It is revoked when the sender is removed or demoted, and the
  sender's role is checked again when it is used. It never changes an existing member's role.
- **Removal** ends access at the next request, and at the next tool call of a run in progress. A run that calls no
  more tools may finish its answer, which is saved with the person's other private data.

  | What a removed member leaves | What happens |
  | --- | --- |
  | Private chats, memories, unshared bases | Kept 30 days in case they return, then deleted |
  | Bases they own that are shared with roles or the workspace | Pass, with their owner grant, to an Owner in the same transaction: the remover if an Owner, else the longest-serving Owner |
  | Uploads to other people's bases | Stay |

  Leaving by choice follows the same table. The retention job deletes what is due after 30 days,
  and the person's name with it. Their row stays, so that someone who comes back is known again.

- **Deleting a company** needs an owner, its typed name and a 30-day wait. Personal workspaces are untouched.
  Its row stays without its name: once a company has existed, decision 8's sharing by role must not come back.

### 10. User rights apply to the selected workspace

`/v1/me` export and erase cover the caller's private data in the selected workspace. In a company, erase keeps
bases shared with others and uploads to them: they are the company's. In the personal workspace nothing changes.

### 11. Limits, audit and unsupported paths

- A company gets its own limits beside each user's; the stricter one wins.
- Every audit event and log line names the verified workspace ID, never its name.
- Agent Server, the Data Gateway and MCP tools refuse company workspaces until each has a design.
- `APP_WORKSPACES_ENABLED` (default off) controls company workspaces and needs
  `APP_CHECKPOINTER=postgres` and `APP_AUTH_MODE=jwt`.
- Rotating `APP_IDENTITY_HASH_KEY` is refused while a company exists: every member would lose their membership.

### 12. Adapt designs, not restricted code

We write our own Python and SQL. No code comes from Dify, whose licence forbids multi-tenant use of its
source, from Open WebUI, or from any `ee/` folder. Any MIT code copied keeps its notice in `NOTICE`.

## Rollout

1. Add the tables and the nullable column. The previous version keeps working beside them.
2. Isolate data and pass the cross-workspace attack suite.
3. Only then can a company be created.

Turning the feature off later hides company data without moving or deleting it; the filters and RLS stay on.
Rolling back to a version that knows no workspaces (v1.4.0 or older) is unsafe once a company exists. It ignores
`X-Workspace-Id`, so what people do in a company is saved in their personal workspace, and personal bases are shared
by role again. The runbook says so; the way back is to fix forward or turn the feature off.

## What this does not do

- It is logical isolation. A customer needing its own database or encryption key gets a separate deployment.
- An operator with database access can read everything, as today.
- Passages a removed member already received or downloaded cannot be recalled.
- One identity provider serves the deployment. Company login (SSO, SCIM) and billing come later.
- Backups hold deleted data until they expire.

## Alternatives

- **A separate deployment per company.** The strongest isolation, available today and still right for a
  first or strict customer. It does not give B2C and B2B on one platform.
- **A schema per tenant** (Onyx). Every migration runs once per tenant, and B2C makes each user a tenant.
- **Workspace from a token claim only.** Ties Neuron to one provider's claim format, and removal waits for
  the token to expire. The claim can still add members later (WS-E05).
- **Application filters only** (what the Langfuse and Dify schemas show). One forgotten filter leaks data.
- **RLS only.** It cannot cover files, caches, limits or LangGraph's tables.
- **A flag on the user instead of a workspace.** One person could not have both personal and company data.
- **A row and an ID for each personal workspace, and a workspace column on every table** (Basejump; this ADR's first
  draft). The security review of 2026-12-24 showed it would break retention, cleanup and re-index jobs, memory expiry
  and today's sharing, for no gain to single users.
- **RLS on LangGraph's tables.** The library owns them and runs its own transactions.

## Amendments

- **ADR 0006.** A workspace is now part of authorization. The identity stays `(iss, sub)`, and the personal
  owner key is unchanged; a company uses a member key. Neuron still stores no passwords, sessions or tokens, but now stores membership and a
  display name.
- **ADR 0014.** Workspaces were out of scope there. "The caller's grants everywhere" becomes "the caller's
  grants inside the selected workspace". Erase changes in company workspaces only (decision 10).

## Consequences

- One missed check could show one company's data to another. The RLS check, the attack suite and the
  rollout order exist for that reason.
- Each request makes one more small database read, measured in WS-04.05.
- Private data has no independent second check, as today: a wrong key would show the wrong person's data. The key is
  computed in one tested place.
- A person's token budget, storage quota and concurrent runs are counted separately in each company. Only operators can
  create companies, and company limits (WS-04.01) come before release.
- Company limits are deployment settings, the same for every company, until plans exist (WS-E06). They use the users'
  ledger and lease tables under the key `workspace:<id>`, so a run in a company makes up to four more short transactions.
- Each new table, route or tool must say how it handles workspaces; the attack suite fails if it does not.
