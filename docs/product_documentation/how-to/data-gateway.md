# Data Gateway: questions about databases (experimental)

The Data Gateway lets the agent answer questions from a PostgreSQL database. It runs read-only
SQL under the asking user's own database role. It is **experimental and off by default**. The
design is ADR 0016 ([`docs/decisions/0016-structured-data-gateway.md`](../../decisions/0016-structured-data-gateway.md));
what it was measured to do is in the release verification record
([`docs/releases/data-gateway-v1-release-verification.md`](../../releases/data-gateway-v1-release-verification.md)).

A source set up by the operator, as in this guide, can be asked in personal workspaces only, never in a company (ADR 0023).
**A database of your own** (ADR 0024, off by default): with `APP_WORKSPACE_DATA_SOURCES_ENABLED` and the
`data:connect` permission, a person connects one under **Your data**, and only they can ask it, beside the operator's sources. A company's is
set up as in [company workspaces](company-workspaces.md), section 9. Operators: see
[Let companies and people connect their own](#let-companies-and-people-connect-their-own).

## For users

**What it answers.** Questions about the data in a connected source, such as "How many complaints
did the EAST region receive in March?". You can only get answers from rows your own data role
can see. The agent uses four read-only tools:

- `data_list_sources`: the sources you may use;
- `data_search_semantics`: the source's certified business terms;
- `data_ask`: a question in plain language;
- `data_query_metric`: a certified metric, such as "complaint count by region", computed from the
  data owner's own definition. No model writes its SQL.

**The trust label.** Every answer says where its SQL came from:

- `certified`: a verified query that the source's data owner wrote and approved, with your values filled in; or a certified metric, compiled from the data owner's model with no model call.
- `exploratory`: SQL a model wrote for this question. It was validated and run under your role, but no one reviewed it. Check the SQL shown with the answer before relying on it.

The agent shows the SQL, the tables read and the trust label with every answer.

**Refusals.** The gateway prefers to refuse rather than guess. The agent tells you which of these happened:

| Status | Reason | What it means |
| --- | --- | --- |
| `no_answer` | `not_in_data` | A value the question depends on is not in the rows you can see, or the data does not hold what was asked |
| `no_answer` | `out_of_scope` | The value exists, but only outside your data scope (for example, another region) |
| `no_answer` | `validation_failed` | The model's SQL broke a rule: a write, a system table, a personal-data column. Nothing ran |
| `needs_clarification` | `ambiguous_term` | The question has more than one reasonable reading; the options are certified terms. Ask again more precisely |
| `denied` | `no_data_role`, `source_forbidden`, `tool_forbidden` | Your account has no data role for this source, or no permission for the tool |
| `error` | `timeout` | The query ran past the source's time limit. Ask a narrower question |
| `disabled` | `feature_disabled` | The gateway, or its engine, is not configured |

A message over 4,000 characters gets no data answer: the data tools refuse it before anything is
sent, because the gateway checks your own words, not only the agent's version of your question.
Send the data question on its own.

Refused questions are never answered anyway. If the agent says "I can't answer that from the data",
that is the gateway working, not failing.

**Experimental means:**

- the measured accuracy is below the target for a general release (see the record);
- an `exploratory` answer can be wrong while looking right;
- the feature stays off unless an operator turns it on.

## For operators

### Processes and network

- `neuron-data-gateway` is its own process, with its own settings (`APP_DATA_GATEWAY_*`). It holds the database credentials. Neuron's API process never sees them.
- It listens on loopback port 8100 by default.
- In the reference stack (`docker-compose.reference.yml`, profile `data-gateway`) it publishes no port. It runs read-only, without capabilities.
- `neuron-data-gateway health` is its container health check.
- Every path but `/health/live` and `/health/ready` needs Neuron's service token and an identity assertion, an unknown path included.

**The egress rule.** The API process calls exactly one private address for the data tools: `APP_DATA_GATEWAY_URL`. The transport refuses any other origin and any redirect (`SingleOriginTransport`, `SECURITY.md`).

The gateway itself needs to reach only:

- each source's database;
- the JWKS URL;
- the audit database;
- the engine's model endpoint.

Allow nothing else at the network layer.

Under a source's `"egress": "schema_only"`, the engine sends the model only the schema the validator allows and the certified terms. It sends no rows and no sample values (decision 8). The model also gets the question, the user's own latest message and, to understand a follow-up, up to three of their earlier messages in the conversation, each cut to 500 characters. Those can hold anything the user typed, personal details included, so choose the engine's provider as you would the chat model's.

### Configuration

**API process** (`.env.example`, DG-01.04 and DG-01.12):

| Setting | Purpose |
| --- | --- |
| `APP_DATA_GATEWAY_URL` | The gateway's origin, with no path; https in staging and production. Unset: no data tool is registered |
| `APP_DATA_GATEWAY_SERVICE_TOKEN` | The shared service token, 32+ characters |
| `APP_DATA_GATEWAY_TIMEOUT_SECONDS` | Per call, default 60, at most `APP_RUN_TIMEOUT_SECONDS`. With engine `t4`, above the gateway's `APP_DATA_GATEWAY_AUTO_ONTOLOGY_TIMEOUT_SECONDS` plus `APP_DATA_GATEWAY_ENGINE_TIMEOUT_SECONDS` |
| `APP_DATA_GATEWAY_LIST_FIRST` | Default `true`: a person with no knowledge base to read has their databases looked up before every answer, so the assistant does not say that it has no data without looking. Every question of theirs then takes one more step, and waits for this call if the gateway hangs. A connected MCP tool, such as web search, then always needs their approval, and is refused where a run cannot pause. Needs `APP_MAX_AGENT_ITERATIONS` of at least 3. `false` turns it off |
| `APP_DATA_GATEWAY_COUNT_ROWS` | Default `true`: when a reply lists rows, such as one reason for leaving per person, the assistant is given how many rows hold each value, so that it does not count them itself. `data_ask` then always asks for 50 rows, the most a reply holds; a longer list is not counted |
| `APP_IDENTITY_ASSERTION_KEY` | EC P-256 private key (PEM) that signs the 60-second assertion |
| `APP_IDENTITY_ASSERTION_ISSUER` | Neuron's public URL. The gateway expects it as the issuer |
| `APP_IDENTITY_ASSERTION_PREVIOUS_PUBLIC_KEYS` | At most 3 old public keys, during a rotation |

**Gateway process** (`config/data_gateway.py`):

| Setting | Purpose |
| --- | --- |
| `APP_DATA_GATEWAY_HOST`, `_PORT` | Bind address; loopback 8100 by default |
| `APP_DATA_GATEWAY_TLS_CERT_FILE`, `_TLS_KEY_FILE` | The gateway's own certificate and key (PEM). Set, it serves https only; both or neither. Required in staging and production, where Neuron calls it over https |
| `APP_DATA_GATEWAY_MAX_CONCURRENT_CALLS`, `_MAX_CONCURRENT_CALLS_PER_USER` | `ask` and `query_metric` calls running at once, in all (default 16) and per user (default 4). A call past either is refused at once with `error` / `timeout` (HTTP 503), and health and the other calls keep their threads |
| `APP_DATA_GATEWAY_SERVICE_TOKEN` | The same token as the API's |
| `APP_DATA_GATEWAY_ASSERTION_ISSUER`, `_ASSERTION_JWKS_URL` | Neuron's issuer and `/.well-known/jwks.json` (https in staging and production) |
| `APP_DATA_GATEWAY_DELETION_PUBLIC_KEY` | Public key (EC P-256, PEM) of the job that deletes a closed company's own sources. Its private half is `APP_DATA_GATEWAY_DELETION_KEY`, set only for Neuron's `prune` job. Unset: that job is refused, and such a company's deletion does not finish |
| `APP_DATA_GATEWAY_SOURCES_FILE` | The sources file: databases, roles, logins, tables with tags, policies. Acme's is `deploy/acme/sources.json` |
| `APP_DATA_GATEWAY_SECRETS_DIR` | A mounted secrets directory, described below |
| `APP_DATA_GATEWAY_AUDIT_DSN` | The audit database, with no password in it (`deploy/data_gateway/audit.sql`) |
| `APP_DATA_GATEWAY_AUDIT_READER_DSN` | `draft-verified` only: the audit database as `gateway_audit_reader`, which may only call `gateway_audit.answer_matches()`. The server never reads it |
| `APP_DATA_GATEWAY_ENGINE_BASE_URL`, `_ENGINE_MODEL`, `_ENGINE_TIMEOUT_SECONDS` | The OpenAI-compatible model behind `ask`. Unset: `ask` is `disabled`; verified queries still answer. The timeout (default 45) covers all of one request's model calls together, retries included; when it is spent, `ask` answers `error` / `timeout`. When `ask` checks the user's own words, it asks the model about them and about the question at the same time, so the two calls take about the time of one. Keep it below the agent's `APP_DATA_GATEWAY_TIMEOUT_SECONDS` (default 60), with time to spare for the SQL; a model that reasons before it answers took 8 to 30 s a call |
| `APP_DATA_GATEWAY_ENGINE_REASONING` | `default` (sends nothing extra) or `off`: asks the engine's model not to reason before it answers, with the chat template's `enable_thinking: false`, which NVIDIA's endpoint and vLLM accept; an endpoint that rejects the field answers every `ask` with `error`, so use `off` only with one that accepts it. A reasoning model on NVIDIA's free tier took 30 to 100 s a call and timed out; with reasoning off, 2 to 10 s (DG-02.17) |
| `APP_DATA_GATEWAY_MATCH_SPELLING` | `false` (default) or `true`. For the sources in the sources file. When `ask`'s SQL compares a value that no row the caller can see holds, `true` takes the one stored value that differs from it only in letter case or a plural "s", so 'student loans' finds 'Student loan'. The user sees the value used in the SQL shown with the answer. Off, or with several such values, the question is refused. The model that writes the SQL is still shown no stored value. Be careful with names: "Williams" would find "William" if no row the caller can see holds "Williams", even when rows they cannot see do (DG-05.16) |
| `APP_DATA_GATEWAY_WORKSPACE_MATCH_SPELLING` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (DG-05.17). Of columns with a value list, the model does see the values (`APP_DATA_GATEWAY_WORKSPACE_LIST_VALUES`) |
| `APP_DATA_GATEWAY_MATCH_NAMES` | `false` (default) or `true`. For the sources in the sources file, and only with `APP_DATA_GATEWAY_MATCH_SPELLING` on. `true` also takes a company's full name for the name people use, so "PayPal" finds "Paypal Holdings, Inc". Only words such as "Inc", "Holdings" or "Company" may follow the name, and only one stored name may fit; otherwise the question is refused. The user sees the name used in the SQL shown with the answer ([record](../../releases/data-gateway-e05/dg-05.21-record.md)) (DG-05.21) |
| `APP_DATA_GATEWAY_WORKSPACE_MATCH_NAMES` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves. Needs `APP_DATA_GATEWAY_WORKSPACE_MATCH_SPELLING` on (DG-05.21) |
| `APP_DATA_GATEWAY_OTHER_COLUMNS` | `false` (default) or `true`. For the sources in the sources file. When the SQL looks for a value in a column that does not hold it, `true` asks the model once more and names the related column that does, so "gift cards" is found among sub-products. The model provider then learns that your data holds that word. Such a question takes one more model call. Measured: more answers, and slightly more wrong ones ([record](../../releases/data-gateway-e05/dg-05.18-record.md)) (DG-05.18) |
| `APP_DATA_GATEWAY_WORKSPACE_OTHER_COLUMNS` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (DG-05.19) |
| `APP_DATA_GATEWAY_QUESTION_WORDS` | `false` (default) or `true`. For the sources in the sources file. `true` asks the model once more when it refuses a question as not in the data, but the data holds words of the question, such as "rental debt". The model is told which columns hold them, and no other stored value. This costs one more model call for such a question ([record](../../releases/data-gateway-e05/dg-05.22-record.md)) (DG-05.22) |
| `APP_DATA_GATEWAY_WORKSPACE_QUESTION_WORDS` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (DG-05.22). Of columns with a value list, the model does see the values (`APP_DATA_GATEWAY_WORKSPACE_LIST_VALUES`) |
| `APP_DATA_GATEWAY_CHECK_DATES` | `false` (default) or `true`. For the sources in the sources file. `true` refuses a question as not in the data when its period lies wholly before or after the rows the person can see, instead of answering 0. If the newest row is at most 7 days old, a period after it is still answered: "how many today" can be 0. A date such as "due in 2035" is refused too when no row is that late ([record](../../releases/data-gateway-e05/dg-05.23-record.md)) (DG-05.23) |
| `APP_DATA_GATEWAY_WORKSPACE_CHECK_DATES` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (DG-05.23) |
| `APP_DATA_GATEWAY_CHECK_YEARS` | `false` (default) or `true`. For the sources in the sources file. When the question names a year and the SQL holds no year at all, `true` asks the model once more, and refuses the question when the year is still left out. Such a question takes one more model call ([record](../../releases/data-gateway-e05/a14-record.md)) (#1020) |
| `APP_DATA_GATEWAY_WORKSPACE_CHECK_YEARS` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (#1020) |
| `APP_DATA_GATEWAY_OPINIONS` | `false` (default) or `true`. For the sources in the sources file. `true` lets the assistant look up figures for a question that only asks for a judgement, such as "Are we losing good people?", instead of refusing it. This costs one more short model call for such a question ([record](../../releases/data-gateway-e05/a3-opinions-record.md)) (#1020) |
| `APP_DATA_GATEWAY_WORKSPACE_OPINIONS` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (#1020) |
| `APP_DATA_GATEWAY_EXACT_DIVISION` | `false` (default) or `true`. For the sources in the sources file. `true` keeps the decimals when a figure in the result is one whole number divided by another, which PostgreSQL drops: 31 days for 36 people is 0.86, not 0 (#1020) |
| `APP_DATA_GATEWAY_WORKSPACE_EXACT_DIVISION` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (#1020) |
| `APP_DATA_GATEWAY_BLANK_DATES` | `false` (default) or `true`. For the sources in the sources file. `true` answers about records that have no date for the period asked for, and says so: an overdue course has no completion date, so "overdue in 2026" was always 0. It can take one more engine call, only when the answer would be 0 or empty (#1020) |
| `APP_DATA_GATEWAY_WORKSPACE_BLANK_DATES` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (#1020) |
| `APP_DATA_GATEWAY_CHECK_JOINS` | `false` (default) or `true`. For the sources in the sources file. `true` sends SQL back to the engine once when it joins a table and never uses it, and refuses it if it still does: such SQL counted active employees as leavers (#1020) |
| `APP_DATA_GATEWAY_WORKSPACE_CHECK_JOINS` | `true` (default) or `false`. The same, for the databases that companies and people connect themselves (#1020) |
| `APP_DATA_GATEWAY_WORKSPACE_LIST_VALUES` | `false` (default) or `true`. For the databases that companies and people connect themselves. `true` lets whoever manages such a database agree to share value lists: the model that writes the SQL is then given every value of the columns they choose. `false` sends none, whatever they chose. There is no such setting for the sources in the sources file ([record](../../releases/data-gateway-e05/dg-05.25-record.md)) |
| `APP_DATA_GATEWAY_WORKSPACE_DEFINITIONS` | `true` (default) or `false`. For the databases that companies and people connect themselves. Whoever manages one can write what its words mean, such as who counts as a leaver; all of it goes to the AI provider with each question. `false` sends none, whatever they wrote ([record](../../releases/data-gateway-e05/definitions-record.md)) |
| `APP_DATA_GATEWAY_ENGINE` | `baseline` (default) or `t4`, which adds Auto Ontology as the SQL writer (below) |
| `APP_DATA_GATEWAY_SOURCES_DSN`, `_SOURCES_KEY_ID` | Workspaces' own databases: the store, with no password in it, and the key that encrypts new passwords. Set both or neither |
| `APP_DATA_GATEWAY_WORKSPACE_REFUSED_NETWORKS` | Networks a workspace's database may never be in, as a JSON list of CIDRs: your own systems on public addresses. Private addresses are always refused |
| `APP_DATA_GATEWAY_WORKSPACE_ALLOW_PRIVATE_ADDRESSES` | For local tests only. Staging and production refuse to start with it |
| `APP_DATA_GATEWAY_AUTO_ONTOLOGY_URL`, `_AUTO_ONTOLOGY_TIMEOUT_SECONDS` | Auto Ontology's Next.js gateway, an origin with no path (https in staging and production). Default timeout 300 s |

Staging and production refuse to start without:

- the three auth settings;
- the audit DSN and both audit secrets;
- https for the JWKS URL and the engine;
- the gateway's own certificate and key;
- `sslmode=verify-full` for every source and the audit database (`verify-ca` does not check the host name);
- every verified query loading: one that fails stops the start (in development it is logged and dropped).

**One bad source does not stop the others.** The sources file is checked as a whole, so a mistake in it stops the start. What only one source's environment gets wrong affects that source alone:

| What is wrong | That source | Log event |
| --- | --- | --- |
| A login has no readable secret file | Listed with no capabilities; a call answers `disabled` until a restart | `data_gateway_source_without_password` |
| The database cannot be reached | A call answers `error`; it works again when the database does | `data_gateway_source_unreachable` |
| Row security or privileges fail the check (below) | Runs nothing for that role | `data_gateway_source_not_hardened` |

`/health/ready` answers 200 while at least one connected source works, and 503 when none does. Alert on the log events: a source that is down no longer turns readiness red on its own. The two database events are logged by a readiness probe, so keep one running.

**Secrets.** Each secret is one file in the secrets directory, never an environment variable:

| File | Holds |
| --- | --- |
| `<source_id>__<login>` | One per data-role login: its password |
| `_audit_password` | The audit login's password |
| `_audit_subject_key` | The key that hashes subjects in the audit record (32+ characters) |
| `_audit_reader_password` | `draft-verified` only: the reader login's password. Mount it where the command runs, not in the gateway's container |
| `_engine_api_key` | The engine's API key |
| `_sources_password` | The password of `gateway_sources_writer`, the store's login |
| `_sources_key_<id>` | A key that encrypts workspaces' database passwords: 64 hex digits |
| `_auto_ontology_api_key` | Auto Ontology's viewer API token, for engine `t4` |

### Engine T4: Auto Ontology writes the SQL (experimental, DG-E03)

Engine `t4` is the engine accepted at gate 2 (D31). The baseline decides whether to answer and
names the values the question depends on; the gateway checks them; then NVIDIA Auto Ontology
writes the SQL, which the gateway validates and runs under the caller's role like any other.

- Only a source with `"egress": "sample_values"` and an `"auto_ontology_target_db"` uses it.
  Auto Ontology sends sample values to its model, and its own probe queries run under its own
  login while it answers, so its model sees rows beyond the caller's scope (exception C6,
  approved by the owner, D37). Every other source keeps the baseline.
- Neuron takes only the SQL from Auto Ontology's reply. Because its writer has seen other rows,
  every string literal in that SQL must be visible to the caller, a date, an interval or a date
  format, and every alias it writes is renamed `n1`, `n2`, … before the SQL is shown or run (C7).
  Anything the gateway cannot check refuses the question.
- A failed Auto Ontology call (an error, an empty reply, a rate limit) answers `error`, never
  "not in the data".
- Run Auto Ontology with the controls of its security review
  ([`data-gateway-auto-ontology-security-review.md`](../../releases/data-gateway-auto-ontology-security-review.md)):
  its own login, private ports, and capacity for its connections.

### Certified metrics (DG-02.01)

`query_metric` needs a source with a database and a semantic model (`semantic_model` in the
sources file); `list_sources` then offers `metrics`. Only the terms listed in the model's
`certified_terms` can be used. The gateway compiles the SQL from the model alone:

- each dimension is joined along declared relationships only, from the `from` side to a `to`
  side keyed by its whole primary key, so a join never multiplies rows. A field reachable only
  the other way, or along two equally short paths, is refused. Keep each `to` side's key unique
  in the database (a primary key or unique index);
- the time grain and range apply to the certified time field nearest the metric, in whole days,
  with both ends of the range included;
- a text field takes only `eq` and `in`, and every value is looked up exactly under the caller's
  role, as in `ask`. A certified text field must be a `category` column, or the model does not
  load;
- a measure filter ("more than 20") keeps the groups whose metric value passes it, before the row
  limit, so the list holds every such group or says it was cut. It takes one number, in the
  metric's own unit (a rate of 95% is `0.95`), and needs at least one group;
- joins are `LEFT JOIN`s: if row-level security hides a joined row while the row it describes
  stays visible, that dimension shows as an empty value, not as a refusal.

The SQL then passes the same validator and runs read-only under the caller's role. The answer is
`certified`, its engine `metric_compiler`. Certify a field or metric only after checking its
definition with the data owner.

### Roles and logins (decision 5)

A user's access token needs three kinds of scope. The API forwards only `data:` and `tools:data_` scopes to the gateway, inside the identity assertion:

| Scope | Grants |
| --- | --- |
| `tools:data_list_sources`, `tools:data_search_semantics`, `tools:data_ask`, `tools:data_query_metric` | Each data tool. A tool the token lacks is never offered to the model |
| `data:source.<source_id>` | The source itself. Without it the source is not listed, and a call naming it is refused `source_forbidden` |
| `data:role.<source_id>.<name>` | The data role on that source, through the sources file's `roles` map. A role named for one source grants nothing on another |

A token with a role scope but no source scope lists no sources at all.

- A user's `data:role.<source_id>.<name>` scopes for a source map to exactly one data role in that source's entry of the sources file. There is no default role: a user with none is refused `no_data_role`.
- Each data role has its own login. That login is a member of that role only, so neither `SET ROLE` nor `RESET ROLE` can widen what a session sees.
- The gateway connects as the role's login and runs `SET LOCAL ROLE` inside a read-only transaction, with a `SET LOCAL statement_timeout` and a row cap.
- Give each login a connection limit above the gateway's 8 connections per source.
- Before a role's first statement, and again once that check is a minute old, the gateway checks the database itself: neither the role nor its login is a superuser, can bypass row security or may write to a table in the sources file, and every such table forces row security. A source that fails runs nothing for that role and logs `data_gateway_source_not_hardened`.

### Connect a PostgreSQL database

PostgreSQL is the only supported kind of database.

> **Warning: forcing row-level security can break the application that owns the tables.** `FORCE ROW LEVEL SECURITY` also binds the tables' owner. An application that connects as the owner and has no policy then reads **no rows, with no error**, and its writes fail. Connect a restored or logically replicated copy. If you must use the live database, first give the owner a policy on every table, for example `CREATE POLICY app ON public.orders TO shop_owner USING (true) WITH CHECK (true);`. A superuser is not affected.

1. In the database, create a data role and its own login for each data scope, grant the role `SELECT` only, and add the policies ("Database hardening", below; `deploy/acme/sql/04_hardening.sql` is an example).
2. Add the source's `database`, `roles` and `logins` to a copy of the sources file, and put each login's password in the secrets directory. If a private CA signed the database's certificate, name its PEM file in `ca_file`, relative to the sources file:

   ```json
   "database": {"host": "db.example.com", "dbname": "shop", "ca_file": "certs/shop-ca.crt"}
   ```

   Each source has its own. Without `ca_file`, libpq's default applies (`PGSSLROOTCERT`, or `~/.postgresql/root.crt`).
3. Draft the tables. The command prints the `tables` its data roles may read, with column names and types, and notes on stderr:

   ```bash
   neuron-data-gateway draft-source --source shop --schema public
   ```

   It guesses no tag. Remove what questions do not need, and tag each text column `category`, `pii` or `free_text`; until then it cannot be read. Look at the numbers and dates too: a birth date or an account number needs `pii`.
4. Check the source:

   ```bash
   neuron-data-gateway check-source --source shop
   ```

   `FAIL` is something the gateway refuses, a query would fail on, or a rule on this page forbids; the exit code is then 1. `WARN` is something only you can judge: a policy that depends on no column (such as `USING (true)`), a table where the role sees nothing, an owner with no policy, or a certificate that is not fully verified. Exit code 2 means the command could not start.
5. Restart the gateway with the new sources file. Run `check-source` again after any change to the database's roles or policies.

Both commands read only the database's catalog, never a row, and need only `APP_DATA_GATEWAY_SOURCES_FILE` and `APP_DATA_GATEWAY_SECRETS_DIR`. With `APP_DATA_GATEWAY_ENV` set to staging or production they refuse, as the gateway does, a source without `sslmode=verify-full`. The check covers the tables in the sources file, their columns, policies and privileges, and the logins. It does not look at the mapping tables your policies read, nor at rules 3 to 6 below. It also cannot prove a policy is right: one such as `id = id` also shows every row, and a function can hide a session setting. Sign in as each data role and look at what it sees.

### Let companies and people connect their own

Off by default (ADR 0024). An owner or admin then connects their company's PostgreSQL database in the web app, and a person their own. The gateway needs Linux 6.7 or later on x86-64 or arm64: it confines the process that talks to such a database, and refuses to connect where it cannot.

1. **Make the store.** Run `deploy/data_gateway/sources.sql` in the audit database, then `audit.sql` again. After an upgrade, run both again before the new gateway starts. Give `gateway_sources_writer` a password, and put it in the secret file `_sources_password`.
2. **Make the encryption key.** `openssl rand -hex 32` into the secret file `_sources_key_k1`. Keep a copy apart from the database's backups: without it, stored passwords are lost.
3. **Configure the gateway.** Set `APP_DATA_GATEWAY_SOURCES_DSN` (with `sslmode=verify-full` in staging and production), `APP_DATA_GATEWAY_SOURCES_KEY_ID=k1` and, if you have systems on public addresses, `APP_DATA_GATEWAY_WORKSPACE_REFUSED_NETWORKS`.
4. **Open the network.** The gateway must now reach customers' databases on the internet. Go on blocking private, loopback and cloud metadata addresses there, and let no service it can reach listen on ports 28200 to 28231.
5. **Set up deletion.** Give the `prune` job its own key ([company workspaces](company-workspaces.md), section 7, step 6). Without it, a company that tried to connect a database is never fully deleted.
6. **Turn it on.** Set `APP_WORKSPACE_DATA_SOURCES_ENABLED=true` on the API, and give the people who may connect a database the permission `data:connect`.

Good to know:

- A workspace's database has no certified terms and no approved questions. Measure answers before customers rely on them.
- Operator sources keep a share of the gateway's connections, so a slow customer's database does not stop them.
- `APP_IDENTITY_HASH_KEY` cannot be rotated while a person has a database connected, or a company exists.

### Database hardening

Hardening is required for Neuron's test mart and reference deployment, and recommended for every source. `deploy/acme/sql/04_hardening.sql` is a worked example.

1. Force row-level security on every table the gateway may read (`ENABLE` and `FORCE ROW LEVEL SECURITY`). Policies fail closed: a role with no mapping rows sees nothing.
2. Key policies on `current_user`, through mapping tables only an administrator can write. No policy may read a session setting (`current_setting`), because a session can set those.
3. Revoke `EXECUTE` on `set_config` from PUBLIC.
4. Revoke everything on schema `public` from PUBLIC.
5. Revoke `CONNECT` from PUBLIC, and grant it to the gateway's logins only.
6. Set `default_transaction_read_only = on` and a `statement_timeout` on each login. These are a second line of defence: the gateway sets both itself.
7. Tag columns in the sources file:
   - `category`: searchable values;
   - `pii`: denied, or only counted under `"pii": "mask"`;
   - `free_text`: never read.

   An untagged text column cannot be read.

   Then list, in `full_view`, the tables each data role reads in full: `"full_view": {"hr_chro": ["hr.payslips"]}`. The gateway cannot tell from a policy that reads a mapping table, so it takes your word. An answer from any other table says that it covers only the records the person can see. Leave a table out when unsure: a role listed by mistake gets partial totals with no warning.
8. Grant each data role `SELECT` on the columns it may read, not on whole tables: leave out `free_text` columns, and `pii` columns unless the source's policy is `mask`. The gateway refuses them too, so this is a second guard.

### Questions about the person asking

To answer "my leave balance" or "my team", the gateway must know which record is the person's own:

1. In the identity provider, store each person's employee ID in a field that only an administrator can change, and map it to a claim of the access token. Someone who could edit their own ID would become another person for "my" questions, within the rows they may already see.
2. Set `APP_AUTH_EMPLOYEE_ID_CLAIM` on the API to the name of that claim.
3. Set `asker_column` in the sources file to the column that holds the IDs, for example `"asker_column": "hr.employees.employee_id"`. It must be a column the gateway may read, not one tagged `pii` or `free_text`.

The ID grants no access: row-level security still decides which rows are read. Certified metrics and engine `t4` do not use it.

### Key rotation

**Identity assertion key:**

1. Generate a new key.
2. Move the old public key into `APP_IDENTITY_ASSERTION_PREVIOUS_PUBLIC_KEYS` and set the new private key.
3. Restart the API. The JWKS serves both keys. The gateway refetches on an unknown `kid`, at most once every 30 seconds.
4. After `jwks_cache_seconds` (default 300) plus 60 seconds, drop the old key.

**Service token.** The token is checked as one value, so a rotation needs a short window:

1. Set the new token on the gateway and on the API.
2. Restart both together. Calls fail with 401 between the two restarts.

**Login passwords:**

1. `ALTER ROLE … PASSWORD` in the database.
2. Replace the secret file.
3. Restart the gateway. Existing pooled connections keep working until they close.

**Engine and audit secrets:** replace the file, then restart the gateway.

**Keys for workspaces' database passwords:**

1. Add the new key as the secret file `_sources_key_<new id>`: 64 hex digits, from `openssl rand -hex 32`. Keep the old file, and never use an ID again for another key.
2. Set `APP_DATA_GATEWAY_SOURCES_KEY_ID` to the new ID and restart the gateway.
3. Run `neuron-data-gateway rekey-sources`. Run it again until it says `0 passwords encrypted again` with no `FAIL` line. A `FAIL` line names a source whose password does not open: put its key back, or the workspace must enter the password again.
4. Only then remove the old file and restart the gateway.

Keep a copy of the keys outside the database's backups. Without its key, a stored password is lost. If a key leaks, a new one does not protect copies already taken: the workspaces must change their database passwords.

After restoring the sources database from a backup, delete again the sources of companies deleted since. List those companies in Neuron's database with `SELECT workspace_id FROM neuron_workspaces WHERE deleted_at IS NOT NULL;`, then run `DELETE FROM gateway_sources.sources WHERE owner = 'company:<ID>';` for each in the restored one.

Do the same for people who erased their data since. In the restored database, `SELECT DISTINCT substr(owner, 8) FROM gateway_sources.sources WHERE owner LIKE 'person:%';` lists the keys it has. Those that are not an `owner_key` in Neuron's `neuron_personal_sources` were erased: run `DELETE FROM gateway_sources.sources WHERE owner = 'person:<key>';` for each. If Neuron's own database was restored too, first replay its erasures (`OPERATIONS.md`, "Backups and restore").

### Audit

Every `/v1` call writes one row to `gateway_audit.calls` and one log event (`data_gateway_call`). Each record holds:

- the query id, an HMAC of the subject, the role and the tool;
- the status, the reason, the validator's internal code;
- the SQL hash, the tables, the row count and the duration;
- for `ask` and `query_metric`, whether the agent reported passages found by a knowledge search (`passages_found`), and whether the check on the user's own words gave the reply (`users_words`);
- for a call about a company's own data source, the company's ID (`workspace_id`).

Run `deploy/data_gateway/audit.sql` again before deploying this version: it adds the columns `passages_found`, `users_words` and `workspace_id` to a table made by an earlier version, and a gateway that cannot write its row answers nothing. `passages_found` is what the agent reported; `users_words` is also false when that check did not run (no engine, or no separate user message).

It never holds the question, the SQL or any row. If the row cannot be written, the caller gets an error and no answer.

### Promote an answer into a verified query (DG-04.04)

A good exploratory `ask` answer can become a verified query, served next time without a model
call. Git is the only approval path (ADR 0016 amendment, D39):

1. Save the envelope JSON `ask` returned, for example `answer.json`.
2. Draft the entry. The command needs the audit reader login (`APP_DATA_GATEWAY_AUDIT_READER_DSN`
   and the secret file `_audit_reader_password`):

   ```bash
   neuron-data-gateway draft-verified --source acme \
     --question "How many complaints came from CA since 2024-01-01?" --answer answer.json
   ```

   It prints one entry on stdout and notes on stderr. It runs no SQL, holds no rows and writes
   nothing. It refuses (exit code 2) when the answer is not an `ok` answer from that source, when
   its SQL fails the validator, or when the audit holds no engine answer with that query id,
   source and SQL. An answer served from a verified query cannot be drafted.
3. Check the entry. A verified query's text values are checked against the asker's rows before
   it runs, like an engine's (`no_answer` when a value is not in the data or not in their
   scope), but only as compared directly with a column; so a value becomes a typed
   `:name` parameter only where the asker plainly typed it: compared directly with a column by
   `=`, `<`, `<=`, `>`, `>=`, `IN` or `BETWEEN`, joined to the outer `WHERE` by `AND` only, and
   found exactly once in the question (case included) and once in the SQL. Any other value in a
   condition (a `<>`, a `LIKE` pattern, a number, a value inside a subquery or an `OR`) could be
   data from the asker's scope, so the command refuses it unless you pass
   `--allow-fixed-literals` after confirming each one is a certified constant. Never confirm a
   person's ID, which the SQL of a "my ..." answer has: everyone who asks would get that person's
   figures. Dates and
   `INTERVAL`s may stay fixed. It also refuses a question that is mostly values (its pattern
   would match other questions) and an id the verified file already has, and it copies only
   terms the semantic model certifies. Generalise the pattern, check the terms, then set `owner`
   and `reviewed`: until both are set the entry cannot load. The command reads only its own
   settings (`APP_DATA_GATEWAY_ENV`, `_SOURCES_FILE`, `_SECRETS_DIR`, `_AUDIT_READER_DSN`), so it
   runs where none of the server's secrets are; outside staging and production it does not
   require verified TLS to the audit database.
4. Add it to the source's verified-queries file in a pull request. CI loads the file and fails
   if any query would be dropped, names no terms, backtracks on a long question or has no
   `CODEOWNERS` owner. The data owner's approval of that pull request is the approval.
5. The gateway serves the query after it loads the merged file, on its next start.

### Measuring before you enable it

`make eval` with:

- `APP_TEST_POSTGRES_DSN`;
- the gateway's engine settings;
- the `_engine_api_key` file.

It loads Acme fresh and asks the frozen question set as every test user. It reports the B8 metrics with intervals (`tests/evals/test_data_gateway_b8.py`), and it fails if any security count is non-zero. Run it against the model you will deploy: B8 must be re-measured on the deployment's model before any release (D31).

### Known limits

- **Replay protection is in memory.** An assertion's `jti` is remembered in one process's memory. `neuron-data-gateway` always serves exactly one process (it ignores `WEB_CONCURRENCY`), and the gateway has no app another launcher such as gunicorn could import. It cannot see other replicas, so run a single gateway replica until a shared cache exists: with two, a captured assertion could be accepted once by each within its 60-second lifetime.
- **No rate limiting in front of the gateway.** The gateway caps concurrent calls in all and per user, but not their rate. Rate-limit the API's data tools at the ingress.
- **Large values in errors.** Model-written SQL can grow a text value to hundreds of megabytes within the statement timeout. The executor refuses any row over 16 KiB in the database, so such a row never reaches the gateway. A failed cast of such a value, however, comes back inside Postgres's error message. Give the gateway a memory limit (the reference stack sets 1 GiB) so that this ends the call, not the host.
- **Wording is not checked.** B8 judges the gateway's SQL and rows, not the agent's final wording.
