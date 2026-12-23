# ADR 0021: Tamper-evident audit log

## Status

Accepted (2026-12-23). The owner asked for one large feature and left the choice and the design to
Claude Code; the owner has not reviewed this ADR yet. Built, off by default.

## Context

Security events (failed sign-ins, denied tools, approvals, deletions) are JSON lines on standard
output (`observability/audit.py`). Whoever can edit the log store can change or remove one, and
nothing shows it. The security review of 2026-10-30 marks this control, "immutable flight
recorder", as failed.

## Decision

1. **A hash chain in Postgres.** With `APP_AUDIT_LOG_ENABLED=true` every event that
   `audit()` emits is also a row of `neuron_audit_log` (migration 39). Its hash is the SHA-256 of
   the previous hash, the entry's number, the database's clock and the exact payload. A change, a
   gap or a missing end breaks the chain.
2. **The app can only append.** The app role has no right on the tables. It may run one
   `SECURITY DEFINER` function, `neuron_audit_append`, which numbers, dates and hashes the
   entries. Production refuses to start if the role can read or change the log.
3. **Anchors go elsewhere.** The tables' owner could rebuild the whole chain, so its newest
   number and hash also go to the audit logger as `audit_log_anchor`: at most once a minute, and at
   shutdown. `verify --anchor` compares the log with one.
4. **Writes never fail or delay a request.** Events are queued in memory and written about every
   half second. The log line stays the immediate record. A failed batch is sent again. Events a full
   queue (10,000) refuses are counted in the chain as `audit_events_dropped`.
5. **Refused requests are counted, not listed.** `limit_exceeded` and `auth_failed` events of one
   kind become one entry per write, with a count, so a flood of requests is not a flood of rows.
   The log line keeps each request ID.
6. **Operators verify and prune.** `audit-log verify` and `audit-log prune` run as the migration
   role. Pruning refuses a log that does not verify, keeps the last deleted hash so the rest still
   verifies, and records that hash as an entry; `verify` refuses a shortened log without one.
7. **Same fields as the log line:** IDs, codes and counts, never content. The payload also gets an
   `event_id`.

## What this does not do

- It detects tampering; it does not prevent it. Without an anchor stored where the database's owner
  cannot edit it, a rebuilt chain verifies.
- The owner can also run or imitate a prune. It then stands in the log, and only an anchor shows more.
- Someone who takes over the app can add false entries, but not change earlier ones. They can also
  hold the head row in an open transaction, which stops other writers until it ends; their queues
  then fill and count what they drop.
- A crash loses the events of the last half second or so, and events still queued while the
  database is down. The log line has them.
- A connection lost just after a commit can store a batch twice; the `event_id` shows it.
- The knowledge worker, Agent Server and the data gateway do not write to it. The worker's database
  role stays shut out of `public`; the gateway has its own audit table.
- With one database role for everything (the free-tier profile) the app owns the tables, so only
  anchors protect them.
- Erasing a user's data leaves their entries, which hold a shortened HMAC owner key, as with the
  log lines today. Prune to the retention period that applies to you.

## Alternatives

- **Only a write-once log store.** Still the best place for anchors, but it depends on a host Neuron
  does not have, and nothing in Neuron could check it.
- **Write in the request's transaction, or fail the request.** Many events have no transaction (a
  failed sign-in), and a slow database would stop every sign-in. The data gateway does fail closed,
  because each of its calls reads company data.
- **Sign each entry with a key in the app.** Whoever takes over the app has the key.
- **A trigger that refuses changes.** The owner can drop it; the app role already has no rights.
