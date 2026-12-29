# A data source for each workspace: research and proposed design

Status: **Draft for owner review**, 2026-12-29. Nothing here is decided until an ADR says so. The ADR and
the backlog stories are not written yet: they wait for the decisions in section 6.

**Question.** A company's owner or admin, or a person in their personal workspace, enters the details of
their own database in the web app. Neuron then answers from that database and no other. How do established
products do this, what can we reuse, and what must change in our code?

**Evidence labels.** *Code*: read in the project's source on 2026-12-29 (commits in section 7).
*Docs*: read on the vendor's page. *Search*: seen only in a search summary, page not opened.
*Tested*: run by us against PostgreSQL 16.

## 1. Answer in short

1. **The established design is the one you described.** An admin adds a connection once, the workspace
   shares it, and members never see the password. Hex, Metabase, Redash, Lightdash and Claude's Slack
   agent all work this way.
2. **Keep our Data Gateway; no project replaces it.** It already does what most of them lack: it checks
   every statement, runs it read-only, and keeps passwords out of the agent's process.
3. **Copy the connection-management patterns, not the code.** The best are from Lightdash (password bound
   to its server), Metabase (network policy), Onyx (key rotation) and Claude's agent (write-only credential store).
4. **One rule of ours blocks this today.** The gateway refuses any database without forced row-level
   security. An ordinary read-only login is refused (*Tested*). ADR 0016 must gain a second access mode.
5. **The main new risk is the address field.** Once customers type a host, they can aim our server at our
   own network. NocoDB shipped exactly this bug in 2026.

## 2. What products do

| Product | Who adds it | Whose login runs the query | Worth copying | Evidence |
| --- | --- | --- | --- | --- |
| Hex | Admins, for a workspace; project editors, for one project | Shared; per-person OAuth for BigQuery, Databricks, Snowflake | Workspace connections are shared with all members by default. Schema filtering limits what "users and AI agents" see, and "does not affect the underlying permissions" | Docs |
| Claude in Slack (Claude Tag) | Owner, or a delegated admin | One service account per connection, shared by everyone where it applies | Separate credential store; setup is write-only ("not displayed again"); the credential is added outside the sandbox and sent only to named hosts; advises a dedicated read-only role | Docs |
| ChatGPT Data plugin | Admin enables; members may connect their own account | Personal or shared connection | Business definitions improve accuracy. PostgreSQL is not in its list of sources | Docs |
| Metabase | Admins | Shared; a paid feature routes each customer to their own database | An unmatched customer gets an error, never another database. Recommends a dedicated read-only user | Docs, Code |
| Databricks Genie, Looker agents | Author | Data access is evaluated as the end user | Known failure: a query stops working when the author whose credential it embeds leaves | [Earlier study](../landscape/products/databricks-genie.md) |
| Power BI gateway | Central admin | Not checked | An agent inside the customer's network connects outwards, so no inbound port is opened | Docs |
| Supabase MCP | Each person | Their own account | Read-only mode and one-project scope; says its prompt-injection defence is "not foolproof" | Docs |
| Julius | Not confirmed | Not confirmed | Advises a dedicated read-only user | Search (pages returned 403) |

**Two models exist.** With a *shared login*, everyone in the workspace sees the same data. With *per-person
login*, the database decides per user, which needs OAuth to the database. Per-person login is offered for
warehouses such as Snowflake and BigQuery; Hex lists it as not applicable for its other databases. We only support
PostgreSQL, so the shared login is the fit.

## 3. What open source does

| Project (stars) | Licence | How it stores and guards a connection (*Code*) | For Neuron |
| --- | --- | --- | --- |
| Superset (76k) | Apache-2.0 | Encrypted password column; tests before saving; masks the password; blocks file-reading database types | Pattern: test, then save |
| Metabase (51k) | AGPL, `enterprise/` commercial | AES-256 with optional binding to the row; admin only; network policy `external-only` by default on its cloud, set by the operator and never in the app; denylist of dangerous parameters | **Pattern: network policy.** Never copy code |
| Onyx (34k) | MIT outside `ee/` | AES-GCM with a key ID in each value, so keys rotate; blocks cloud metadata addresses. The encryption is in `ee/` | **Pattern: key ID.** Never copy `ee/` |
| Redash (29k) | BSD-2-Clause | One encrypted options field per organisation; admin only; a placeholder replaces the secret | Pattern: simple org model |
| Dify (164k) | Apache-2.0 today (see note) | A key pair per tenant; per-credential member permissions | Per-tenant keys are more than we need now |
| MCP Toolbox (17k) | Apache-2.0 | Sources in a YAML file, passwords from the environment | Same limit as our sources file |
| Lightdash (6.3k) | MIT outside `ee/` | Organisation and personal credentials in separate tables, AES-256-GCM, list of old keys; secrets stripped from replies; **a saved password is reused only if the destination is unchanged** | **Closest match for the data model** |
| DBHub (4.2k) | MIT | TOML file; reloads without a restart and refuses calls to a source that changed mid-call | Pattern: live reload |
| nao (2.1k) | Apache-2.0, marked files commercial | A web backend hands credentials to a separate service to test and prepare; accepts only a bare public host name; test returns schemas and tables | **Closest match for our two-process shape** |

WrenAI (19k) was cloned, but its connection code was not studied.

*Dify licence.* ADR 0023 says it forbids multi-tenant use. The `LICENSE` file read today is Apache-2.0 without
that clause. Our no-copy rule stands until someone reviews this properly.

### Known failures to design against

| Failure | Source | Our control |
| --- | --- | --- |
| The connection test opened a socket to any host, private ones included (NocoDB, CVE-2026-47382, fixed in 2026.05.1) | Search | Resolve once, refuse non-public addresses, connect to the checked address |
| Extra connection parameters let an admin read files from the server (Metabase, CVE-2026-50147) | Search | Fixed fields only: no connection string or free parameters reach the driver |
| Change the host, keep the masked password, press Test: the password goes to the attacker's server. Lightdash prevents this; the Metabase and Redash merge code we read has no such check | Code | Changing host, port, database or user requires the password again |
| Injected text in data steered an agent with full access into leaking tables (Supabase MCP, 2025) | Search | Read-only login; results already count as untrusted and taint the run |
| A connection dies when its creator leaves (Databricks) | Earlier study | The source belongs to the workspace, not to a person |

## 4. What our code does today

| Area | Today | Change needed |
| --- | --- | --- |
| Source list | `load_sources()` reads one JSON file at start; `create_app()` builds fixed dictionaries of sources, executors and engines | A registry that changes while running |
| Passwords | Files in the secrets directory (`config/data_gateway.py`) | An encrypted store owned by the gateway |
| Who may use a source | Token scopes `data:source.<id>` and `data:role.<id>.<name>` (`can_use`, `mapped_role`) | For managed sources, the verified workspace decides. File sources stay as they are |
| Identity sent to the gateway | `sub`, `idp`, `scp`, `run`; **no workspace** (`identity_assertion.mint`) | Add signed workspace ID and role claims; the gateway must reject malformed ones |
| Data tools in a company | Refused, `in_workspaces` is off (`tools/registry.py`) | Turn on once isolation is proven, and re-check membership on each call as the memory tools do |
| Row-level security | Required on every table (`not_hardened` in `executor.py`) | A second mode, "everyone here sees the same data" |
| Address checks | None on database hosts. `DatabaseConfig.host` also accepts `a.com,b.com` and `/var/run/postgresql` (*Tested*), which libpq reads as a host list and a socket path | Bare host name, public address, pinned |
| Certificates | `ca_file` is a path on our server; production needs `verify-full` | Accept pasted CA text, and use public CAs when none is given (not tested yet) |
| Table set-up | `draft-source` and `check-source` commands (`onboard.py`) | Reuse the same functions behind the web form |
| Column rules | Untagged text columns cannot be read; no tag is guessed | A review step in the form. Without it, most text questions fail |
| Table names | Only plain lower-case names; others are skipped | A real limit: tables such as `"OrderItems"` cannot be used. Tell the user, and decide later |
| Capacity | 8 connections per source, one process, 16 calls at once | A cap across all sources, closing idle ones; a fair share per workspace |
| Verdict cache | Keyed on person, source, role and terms, but not on the table list (`ask.py`) | Add the source's version, or an edited source can give an old refusal for five minutes |
| Audit | `gateway_audit.calls` has no workspace column and allows only five tool names | Add both |
| Web app | The company page has People, Invitations, Usage and Settings tabs | Add a "Data" tab, and the same screen for a personal workspace |

**Two facts we tested.**

- With only the row-security rule lifted, a read-only login works, while a login that can write and one that
  bypasses row security are still refused. The new mode can therefore keep every other check.
- Connecting to a checked address while verifying the certificate against the typed name works, and a
  certificate for another name is refused. This closes the gap between checking a name and using it.

## 5. Proposed design

```
Browser ──> Neuron API ──────────────> Data Gateway ──────────> customer's PostgreSQL
            checks login, workspace     checks signed workspace   read-only login,
            and owner/admin role        stores encrypted password public address, TLS
            never stores the password   validates and runs SQL
```

1. **The gateway owns sources and passwords**, in its own schema with its own login. The API passes a new
   password through once and never stores or logs it. No reply ever contains a password.
2. **A source belongs to one workspace**, or to one person when personal. Its ID is random and unguessable
   from the name. A request for another workspace's source gets the same answer as one that does not exist.
3. **Owners and admins manage; members only ask.** The token must allow it too, as ADR 0023 requires.
4. **Encryption:** AES-256-GCM, each value carrying a key ID and bound to its source and workspace, so a
   copied row cannot be opened elsewhere. Keys come from a secret file; two can be active during rotation.
   A managed key service can replace the file later.
5. **Set-up in five steps:** copy a ready-made SQL script that creates a read-only login; enter the details;
   test; choose tables and mark text columns "use", "count only" or "hide"; save. Nothing is on before the last step.
6. **Everyone in the workspace sees the same data**, stated on the form. Operator-managed sources with roles
   and row-level security keep working unchanged.
7. **Edits apply without a restart.** Turning off or deleting a source stops the next call. Deleting removes
   the password at once.
8. **PostgreSQL over the public internet with TLS only.** SSH tunnels, an outbound agent such as Power BI's, per-person
   OAuth and other databases wait for a customer who needs them.

### Why not the alternatives

| Alternative | Reason |
| --- | --- |
| Adopt Metabase, Lightdash or nao as the backend | A second product with its own users and permissions. Metabase's AGPL and paid tenant routing add to that |
| Store passwords in the API's database | Breaks ADR 0016: the process that handles model output would hold database credentials |
| One gateway per company | Strongest isolation and still right for a strict customer, but heavy for one tenant per personal user |
| Let the web form write the JSON file | No safe concurrent edits, no encryption, needs a restart |

### Proposed stories (epic DG-E05, not yet in the backlog)

| # | Story | Size | After |
| --- | --- | --- | --- |
| 1 | ADR 0016 and 0023 amendments and a threat model | M | Decisions |
| 2 | "Same data for everyone" access mode; every other check kept | S | 1 |
| 3 | Safe address: bare host, public only, pinned; TLS with public or pasted CA | M | 1 |
| 4 | Encrypted source store with its own login and key rotation | M | 1 |
| 5 | Signed workspace in the identity assertion; workspace in the audit | M | 1 |
| 6 | Live registry: load, change, stop; connection limits; cache keyed on version | L | 2, 4, 5 |
| 7 | Gateway operations: test, list tables, save, turn off, delete | M | 3, 6 |
| 8 | Neuron API routes and permission; cross-workspace attack cases | M | 7 |
| 9 | Data tools inside a company, with membership re-checked | S | 8 |
| 10 | Web app: company "Data" tab and set-up steps | L | 8 |
| 11 | Personal data source | S | 9, 10 |
| 12 | Company deletion, personal erase, export without passwords | S | 8 |
| 13 | End-to-end check on a real outside database, security review, guide | M | all |

A company cannot use its source before story 9, and story 9 cannot merge before the attack cases in story 8 pass.

## 6. Decisions for the owner

| # | Question | Recommendation |
| --- | --- | --- |
| Q1 | Does everyone in a workspace see the same data? | **Yes** for the first version. It relaxes ADR 0016 decision 5 for these sources only |
| Q2 | Who manages a company's source? | **Owners and admins** |
| Q3 | Companies first, or personal at the same time? | **Companies first**; personal reuses the same parts (story 11) |
| Q4 | Allow databases on private networks? | **Not yet.** Public address and TLS only |
| Q5 | Table and column names, and the question, go to the AI provider. Is that acceptable for customers' databases? | **Yes, if the form says so** and rows are not sent to the model that writes the SQL. The chat model does see the result rows, as today |

**A standing decision also applies.** D43 keeps the gateway off and unreleased because no hosted deployment is
planned. This work can be built and tested locally, but offering it to customers needs that decision reopened.

**Still unknown:** how accurate answers are on a customer's database with no business definitions. Such answers would be
labelled `exploratory`. Story 13 measures this before any claim is made.

## 7. Sources

Read on 2026-12-29.

- Hex: [data connections](https://learn.hex.tech/docs/connect-to-data/data-connections/data-connections-introduction)
- Claude Tag: [connections](https://claude.com/docs/claude-tag/admins/add-connections), [Snowflake](https://claude.com/docs/claude-tag/admins/connections/snowflake), [security and data](https://claude.com/docs/claude-tag/concepts/security-and-data)
- OpenAI: [Data plugin](https://help.openai.com/en/articles/20001518-using-the-data-plugin-in-chatgpt-work-and-codex), [Snowflake template](https://help.openai.com/en/articles/20001249-set-up-the-snowflake-app-template-in-chatgpt), [admin FAQ](https://learn.chatgpt.com/docs/enterprise/work-admin-faq) (partly summarised)
- Metabase: [users and roles](https://www.metabase.com/docs/latest/databases/users-roles-privileges), [encryption](https://www.metabase.com/docs/latest/databases/encrypting-details-at-rest), [database routing](https://www.metabase.com/docs/latest/permissions/database-routing)
- [Power BI gateway](https://learn.microsoft.com/en-us/power-bi/connect-data/service-gateway-onprem), [Supabase MCP](https://supabase.com/docs/guides/ai-tools/mcp)
- Search summaries only: [CVE-2026-47382](https://nvd.nist.gov/vuln/detail/CVE-2026-47382), [CVE-2026-50147](https://nvd.nist.gov/vuln/detail/CVE-2026-50147), [Supabase MCP leak](https://simonwillison.net/2025/Jul/6/supabase-mcp-lethal-trifecta/), [Julius](https://julius.ai/articles/how-can-i-connect-ai-to-my-postgres)
- Code: Superset `934e4e1`, Metabase `a0cec64`, Onyx `c134570`, Redash `9c5f14b`, Dify `a9dee93`, MCP Toolbox `fceee0d`, Lightdash `212b302`, DBHub `f621193`, nao `ce9f916`, WrenAI `704dd6e`. Star counts from shields.io, rounded.
