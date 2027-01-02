# ADR 0024: A data source for each workspace

## Status

Accepted (2026-12-29, owner approval). The owner approved decisions D44 to D48 below, then this text. Nothing is
built. Stories are in epic DG-E05 of the
[Data Gateway backlog](../product/NEURON_DATA_GATEWAY_BACKLOG.md). Amends ADR 0016 and ADR 0023 (see "Amendments").

**Tightened after acceptance, confirmed by the owner (2026-12-29).** The security review for the threat model (DG-05.01) added decision 13, and
stricter rules in decisions 4, 6, 7, 8, 11 and 12. D44 to D48 are unchanged.

D43 still applies: the Data Gateway is off by default and unreleased. This work may be built and tested
locally. Offering it to customers needs a new owner decision.

## Context

The Data Gateway answers questions from databases listed in a file that an operator writes. Adding one needs a
restart, and company workspaces cannot use the gateway at all. The owner wants a company's owner or
admin, or a person in their personal workspace, to enter their own database in the web app, and Neuron to
answer from that database only.

The evidence is in the [research](../research/data-analytics/proposals/WORKSPACE_DATA_SOURCES_RESEARCH.md).
Hex, Metabase, Redash and Lightdash share one design: an admin adds the connection once, the
workspace shares it, and nobody can read the password back. We adapt that design and keep our gateway.

Two things change once customers enter their own database:

- **They choose the address**, so they could point our server at our own network.
- **They control the server.** Every limit the gateway sets today is enforced by the database itself. In a test on
  2026-12-29 with a one-second statement timeout, a server that never replied was still holding the call when we stopped
  at 20 seconds, and one that sent endless data took the gateway to 1.5 GB in about a second.

## Owner decisions (approved 2026-12-29)

| # | Question | Decision |
| --- | --- | --- |
| D44 | Does everyone in a workspace see the same data? | Yes, in the first version |
| D45 | Who manages a company's data source? | Owners and admins |
| D46 | Companies or personal workspaces first? | Companies first; personal reuses the same parts |
| D47 | Databases on private networks? | Not yet: public addresses and verified TLS only |
| D48 | May table names, column names and questions go to the AI provider? | Yes, if the form says so. Rows do not go to the model that writes the SQL; the chat model sees result rows, as today. *Amended by decision 16: the values of a column that an owner or admin chose do go to it*. *Confirmed 2026-12-31: up to 50 rows for a question go to the AI provider, which writes the answer; value lists are an extra, off by default* |

## Decision

"Operator source" means one in today's sources file. "Workspace source" means one added in the web app.

### 1. A workspace source belongs to one workspace

It belongs to one company, or to one person's personal workspace, never to the person who typed it in. It stays when they leave.
Its ID is random, starts with `ws_`, and is never reused. Operator sources may not use that prefix.

In a company, only that company's own sources exist. In a personal workspace, a person has their own source
plus any operator sources their token allows, as today. A source of another workspace gets the same answer as one
that does not exist.

### 2. The gateway stores the password; the API never does

The gateway keeps workspace sources in its own schema, `gateway_sources`, with its own database login, set up like its
audit table. The API passes a new password through once and neither stores nor logs it. No reply contains
a password, not even masked: it says only that one is set.

Passwords are encrypted with AES-256-GCM. Each value carries the ID of the key that made it. The keys come from
secret files: one writes, older ones only read until a command has re-encrypted everything.

**Each password is bound to its source, its owner and its destination** (host, port, database, user and certificate). The gateway
rebuilds that binding from the caller's *signed* workspace, not from the stored row. A row copied to another
company, or pointed at another server, cannot be decrypted. Changing the destination therefore always needs the password again.
Another host, port or database name also starts with no tables chosen.

### 3. The signed assertion names the workspace

The identity assertion gains the verified company ID and role, or the personal owner key. As today, it is
minted from the verified login and never from a tool argument, prompt or graph state.

Such an assertion has a new audience, `neuron-data-gateway-workspace`. A gateway from before this ADR refuses it,
instead of ignoring the workspace and answering from operator sources.

### 4. Owners and admins manage; members ask

Managing needs the owner or admin role **and** a new token permission, `data:connect`. The API and the gateway each check both.
Members see a source's title and whether it works, never its host, database or user name. Answers, citations, prompts and the
audit say `workspace` where an operator source names its data role, because here that would be the database user name.

Asking needs the existing `tools:data_*` permissions. It does not need `data:source.*` or `data:role.*`: those name operator
sources, and nobody can put a random ID in a token in advance. Membership is checked again at every data tool call, as for memory tools.

### 5. One read-only login; everyone sees the same rows

A workspace source has one database login and no data roles. It does not need forced row-level security. The
gateway still refuses to run anything when the login is a superuser, can bypass row security, or may write to
any table it can reach. That is wider than today's check, which covers only the source's own tables.

The form says that everyone in the workspace can see what this login can see. Operator sources
keep every rule of ADR 0016 decision 5.

### 6. Only a public address, checked and then used

- The host is one DNS name: no IP address, list, socket path or connection string. Only host, port,
  database, user, password and an optional CA certificate are accepted.
- The gateway resolves the name for every new connection, refuses it if **any** address is not public, and connects to the
  address it checked. The certificate must match the name (`verify-full`).
- The CA certificate is pasted as text. Without one, public CAs are used.
- Only the form's values count: driver settings from the environment or files (`PGHOSTADDR`, `~/.pgpass`, client
  certificates) are ignored, and an empty password is refused.
- The operator can also list networks to refuse, for Neuron's own systems on public addresses. They are compared with the
  resolved address, so another name for the same server does not help.
  The network itself should block private addresses too, apart from the gateway's own services.
- A setting allows private addresses for local tests. Staging and production refuse to start with it.

### 7. A customer's server is hostile

**Every** connection to a workspace source is made by a separate child process with a memory limit: tests, table lists and
login checks as well as questions. The gateway kills it at a deadline the database cannot influence. The readiness check never
connects to a workspace source.

The child is started fresh, not forked, and may be kept briefly for the same source. It cannot read the gateway's keys or memory,
holds one source's password, and cannot reach the internal network. It answers in plain data with a size limit, never in a format
that can run code.

*Changed by DG-05.04 (2026-12-29):* this said the child runs as another user. The gateway's container has no privilege to change
user, so the child gives up its rights instead, with Linux's Landlock and seccomp, and connects only through the gateway. Where
these are missing, workspace sources do not run. See `docs/releases/data-gateway-e05/dg-05.04-containment-record.md`.

Connections are limited per source and across all workspace sources, idle ones are closed, and each
owner has its own limit on calls at once. Part of the total stays reserved for operator sources. Several hostile
companies together could still slow other workspace sources; DG-05.04 measures how much.

### 8. Nothing is on until someone has chosen the columns

1. **Prepare.** The form gives a SQL script that creates a read-only login.
2. **Connect.** The gateway tests the details and saves them, encrypted, only if the test passes. The result is a draft.
3. **Choose tables** from the list the gateway reads from the database's catalog.
4. **Review columns.** Text columns start hidden. Each can be shown, or only counted. Numbers and
   dates start shown, with a reminder that they can be personal data too.
5. **Turn on.** Until then nobody can ask. A draft left for 24 hours is deleted.

If a column's type changes later in the database, that column is hidden, within 60 seconds, until it is reviewed again.

### 9. Changes apply to the next call

The gateway reads a source's current version from its store on every call, and again just before a
statement runs. Turning a source off or deleting it needs no restart. Every cache is keyed on the version. Two
people editing at once cannot overwrite each other: the second is told to reload.

### 10. Answers are exploratory

A workspace source has no certified terms, metrics or verified queries, so its answers are always labelled
`exploratory`, and `query_metric` stays `disabled`. Accuracy on such a source is not known. It is measured before release (DG-05.14).

### 11. Leaving, deleting and exporting

- **Deleting a source** removes its password and settings at once. Answers already in chats stay there.
- **When an owner or admin who managed it leaves**, the app reminds the others to change the database password, because Neuron
  cannot know who else has it. Neuron keeps who typed each password, and when, never the password itself.
- **Deleting a company** makes its sources unusable at once, since nobody can enter. They are deleted after the 30 days with
  everything else. The company is marked as having had a source, so its deletion cannot finish until the
  gateway confirms they are gone. The job that does this signs with its own key, which the gateway accepts for nothing else.
- **The identity key** cannot be rotated while a personal source exists, as already holds for companies: personal sources are
  filed under a key made from it.
- **Personal erase** covers the person's own source. **Export** includes a source's settings, never its password.

### 12. Audit

Both the API and the gateway record who tested, added, changed, turned off or deleted a source, with the
workspace ID. The gateway's record of each question gains the workspace ID. Neither holds a host, user name, password,
question or row. Failed connection tests are recorded too.

### 13. A question can carry private text to the company's database

Part of a question can reach the database as a value in the SQL, and whoever runs the database can read its query log. So an admin
could plant a row that tells the model to look up a member's private notes and put them in the next question.

In a company, once a run has read anything other than that same source (knowledge, memory, the web, another source), a further question to
the source needs the member's approval, showing the exact text. This uses the approval step that MCP tools already have. A run that cannot pause
is refused. The app also tells members that the company can see what they ask its database.

**What this does not cover:** what the member typed themselves earlier in the same chat, and answers that read nothing. A planted row
could have the model repeat those in a question, with no approval. Asking about them too would make nearly every follow-up question wait.

*Decided 2026-12-30 (the owner asked for the recommendation, DG-05.20):* accepted, and the app now says so wherever such a source is asked.
Comparable products do the same: [Databricks Genie](https://docs.databricks.com/aws/en/genie-agents/talk-to-genie) and
[Snowflake Cortex Analyst](https://www.snowflake.com/engineering-blog/cortex-analyst-multi-turn-conversations-support) use the earlier
messages of a chat for a follow-up question, and people with rights on the source can review what was asked. ChatGPT has a setting to
[let apps read without asking](https://help.openai.com/en/articles/20001495-managing-app-permissions-in-chatgpt) and to ask before changes.

*Amended 2026-12-30 (owner's choice, DG-05.17):* the same holds in a personal workspace for the person's own source, as someone else
may run that database. A question to the operator's source still does not wait there. A wrong source ID is no longer filled in with the
person's own source, because the approval was decided on the ID the model gave.

*Amended 2026-12-31 (DG-05.24):* the same now holds in a company. Until then a wrong ID was filled in with the company's only source, so a
question with a wrong ID had to wait. The model often guesses the ID from a chat's second question on, and members were asked to approve
questions to the only database the chat had read.

*Amended 2027-01-01 (owner's choice, #1020):* in a workspace with documents as well, nearly every question waited, since each run searches the
documents first and then has to query the data (ADR 0016). Two changes, and a question after anything was read still waits:

- A knowledge search that found nothing read nothing, so it does not count. That the documents hold nothing on a subject can reach the database.
- An answer that cites a passage the run found, or that lists the knowledge bases to say what can be asked, stands: the run is not made to query a
  database when that question would wait. The model may still choose to ask. Measured in
  [the record](../releases/data-gateway-e05/approval-record.md).

### 14. Off by default

`APP_WORKSPACE_DATA_SOURCES_ENABLED` turns it on in the API and needs the Data Gateway. The gateway
accepts workspace sources only when its store and key are configured. Company sources also need `APP_WORKSPACES_ENABLED`.

### 15. Links are text once a chat has read a workspace's database and something else

*Added 2026-12-30 (owner's choice, DG-05.17).* A planted row could make an answer end with a link that holds the member's private notes, and
a click would send them. So once a conversation has read a workspace's own source (a company's or a person's) and anything else, the
answer and every later one carry `plain_links`. The web app then shows a link as its label and host, with nothing to click. While an answer is still
arriving, no link in it can be clicked. Another client of the API must do the same.

**What this does not cover:** a person who copies an address and opens it.

### 16. An owner or admin may let the SQL-writing model see all values of a column

*Added 2026-12-31 (asked for by the owner, DG-05.25; amends D48).* Most missed answers were values that people word differently from what is
stored. The model could not know, because it saw no value. So a text column can now be "shown, with a value list": every different value of
it goes to the AI provider with each question.

- **Off at two levels (owner's choice).** The operator's switch, `APP_DATA_GATEWAY_WORKSPACE_LIST_VALUES`, is off by default; while it is, no
  value is sent, whatever was chosen. With it on, whoever manages a source must agree to share value lists for that source, then choose the
  columns. The server refuses a list without that agreement, and the audit log records who agreed and when. Taking it back removes the lists.
- **Only a shown text column** of a workspace's own source can have a list. Operators' sources cannot. The form says what is sent, and not to
  choose names of people or other personal data. Neuron cannot check that.
- **All or nothing.** A column with more than 1,000 different values, or one longer than 200 characters, is not listed, so the model
  never takes a part for the whole. Nor is one past 20 columns or 40,000 characters for the source.
- **Read as any question is:** by the source's read-only login, with the reading recorded. The values are kept in the gateway's memory for
  5 minutes, so a new value can take that long to appear.
- **Stored values are untrusted text in the prompt.** They can mislead the model, but its SQL is validated and read-only as before, on the same
  source, with the same columns allowed.

### 17. A workspace may write its own definitions

*Added 2027-01-02 (#1020, DG-05.30; accepted by the owner). Amends decision 10.* A company's words have its own meaning:
asked for the attrition rate, Neuron counted dismissed people, while the company's policy counts only those who resigned. An owner or admin,
or a person for their own database, can write short definitions, such as "High performer: rated 4 or more in the H1-2026 review cycle".

- **A name and a text**, for one source: at most 50, a name of up to 60 characters and a text of up to 300, each on one line.
- **Who manages the source writes them**, with the checks of decision 4. A change counts from the next question (decision 9), and the audit says
  who changed them and when, not the text. Members see the definitions, so that they know what a figure means.
- **All of them go to the AI provider with each question.** The form says so, and not to write personal data in them.
- **Answers stay `exploratory`.** A definition is a text that the model follows, not a formula that Neuron computes. An answer names the
  definitions the model says it used and never calls them certified.
- **A definition is untrusted text in the prompt**, as a stored value is (decision 16). It gives no access: the SQL is validated and read-only as
  before, on the same source and columns.
- **The operator can turn it off** with `APP_DATA_GATEWAY_WORKSPACE_DEFINITIONS`. With no definitions, the prompt is the one used today.
- **Measured** in [the record](../releases/data-gateway-e05/definitions-record.md). Definitions of who or what to count work well. Rates, above all
  for one department, are still often wrong, so the form says to check a rate before relying on it.

**Not chosen.** *Telling the assistant to repeat the policy's wording in its question* depends on the model each time and needs a policy document.
*Certified metrics for workspaces* would compute a rate the same way every time, but someone has to write SQL or build a formula on a screen. It can
come later for rates.

### 18. A workspace may define a rate as a formula (proposed)

*Proposed 2027-01-02 (#1020). Not accepted yet.* Definitions work for who or what to count, not for rates. Asked for a rate, the
model was right in 20 of 43 tries. With a fixed formula, and the model only choosing the rate, the group and the period, it was 44 of 44
([record](../releases/data-gateway-e05/rates-record.md)). Attrition and similar rates are figures that people act on.

- **A rate is two parts**: what is counted, and what it is divided by. Each part counts the rows of one table, or adds up one of its columns, under
  conditions on its columns. Each part says which date the period in a question applies to, or that it counts as of today.
- **Who manages the source builds it on a form**, from the tables and columns they shared. There is no SQL to write. Before saving, they see both
  counts and the result for the whole company, to compare with a figure they know.
- **Neuron writes the SQL from the formula**, as it does for an operator's certified metrics. The same request always gives the same SQL, and it is
  validated and run read-only like any other.
- **Grouping and filtering** use columns that both parts reach through the database's own foreign keys, such as the department. Without such keys a
  rate is given for the whole only.
- **The model fills in a form**: rate, group, filters, period, and the words of the question that fit none of these. Any such word, or a value that
  is not in the data, is refused and never ignored.
- **The assistant is told the names of the rates**, so that it asks for the rate and not for its parts.
- **An answer shows the rate's name and both counts.** It is not called certified: no operator has reviewed the formula.
- **A rate replaces a definition of the same name** and has its own off switch for the operator. Names and texts go to the AI provider, as
  definitions do.

**Not chosen.** *The model counts each part and Neuron divides*: 4 of 44 right. *More instructions about definitions*: a small gain, and attrition
for one department stayed wrong. *The owner writes SQL*: most owners cannot, and a mistake in it would look exact.

**Still to find out** before it is switched on: whether an owner can build a formula without help, and the same questions through the chat.

## Threats

The main ones. The full list is in the [threat model](../security/threat-model-workspaces.md#workspace-data-sources-adr-0024).

| Attack | Control | Story |
| --- | --- | --- |
| Name another workspace's source | Owner comes from the signed assertion; the password cannot be decrypted for another owner | DG-05.05, .06, .10 |
| Aim our server at a private or metadata address | Public addresses only, checked address used, network block | DG-05.03 |
| Use "Test" to scan other people's servers | Admins only, few tests an hour, one fixed error for every unreachable server, audited | DG-05.08 |
| Point a saved password at another server | Bound to its destination | DG-05.05 |
| Hang or flood the gateway from a customer's database | Child process with a deadline and memory limit | DG-05.04 |
| Text in the data tells the model to put a member's private notes in a question | The member approves the exact text (decision 13) | DG-05.10 |
| A member reads the connection details | Title and state only | DG-05.09 |
| Password in a log, error or validation message | Secret type end to end; a test searches every output for it | DG-05.08, .09 |
| Removed admin still knows the password | Reminder to change it; only the customer can | DG-05.12 |

## What this does not do

- **Different data for different people in one workspace.** Operator sources with data roles still can.
- **Private networks, SSH tunnels, or an agent inside the customer's network.** Some customers cannot connect at first.
- **Personal database logins (OAuth), and databases other than PostgreSQL.**
- **Certified terms and metrics** for workspace sources. A workspace's own definitions (decision 17) are not certified.
- **Protect against our operator.** Someone holding both the store and its key can decrypt passwords. A managed key service can come later.
- **Tables or columns with mixed-case names** or spaces. They are listed as unusable, with the reason.

## Alternatives

- **Adopt Metabase, Lightdash or nao as the backend.** It adds a second product with its own users and permissions.
- **Keep passwords in the API's database.** Simpler, but the process that handles model output would hold database
  credentials, which ADR 0016 forbids.
- **A gateway per company.** The strongest isolation, and still right for a strict customer. Too heavy when every person is a workspace.
- **Let the form write the sources file.** No encryption, no safe concurrent edits, and a restart for each change.
- **Require row-level security from customers.** It would allow access by role, but most databases do not have it, and
  forcing it can break the customer's own application.
- **Row-level security on the store.** The gateway has one login for all workspaces, so the encryption binding gives the second check instead.

## Amendments

- **D48, by decision 16 (2026-12-31).** The model that writes the SQL sees the values of the columns someone chose for it.
- **ADR 0016 decision 5.** Row-level security and one login per data role are required for operator sources only.
- **ADR 0016, "PostgreSQL sources stand alone".** The screen, the registry without a restart and the address check, listed there as
  not built, are designed here.
- **ADR 0016 decision 2.** The assertion may carry a workspace, under its own audience.
- **ADR 0023 decision 11.** The Data Gateway will accept company workspaces, for their own sources only. Agent Server and MCP
  tools still refuse them.
- **`AGENTS.md`, "Data Gateway Boundaries".** `services/` may import one new module of request and reply models for managing
  sources. It changes with the code.

## Consequences

- The gateway becomes stateful: its store and key need backup, and losing the key means every customer enters their password again.
- Questions that combine documents and company data pause for approval, which is slower for the member.
- The gateway now needs a route to the internet, which today's operator-only setup may not have.
- Deploy the gateway before the API, and run the audit script before the gateway.
- Customers' data passes through our servers and the AI provider. Terms and privacy text need the owner's review before release.
