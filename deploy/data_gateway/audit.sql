-- The Data Gateway's audit table (DG-01.13, #690). Run once by an administrator, in a database
-- the gateway's data logins cannot reach. The gateway connects as `gateway_audit_writer`, which
-- may only insert: no record can be changed or removed through the gateway.
-- The writer's password is set separately and mounted as the secret file `_audit_password`.
-- A compromised gateway could still insert false rows; it cannot change or remove real ones.

CREATE SCHEMA IF NOT EXISTS gateway_audit;

CREATE TABLE IF NOT EXISTS gateway_audit.calls (
    query_id       text PRIMARY KEY CHECK (query_id ~ '^[0-9a-f]{32}$'),
    at             timestamptz NOT NULL,
    subject_hash   text CHECK (subject_hash ~ '^[0-9a-f]{64}$'),
    source_id      text CHECK (source_id ~ '^[a-z][a-z0-9_]{0,62}$'),
    tool           text NOT NULL
        CHECK (tool IN ('list_sources', 'search_semantics', 'ask', 'query_metric', 'other')),
    engine         text CHECK (engine ~ '^[a-z0-9][a-z0-9_.-]{0,62}$'),
    engine_version text CHECK (engine_version ~ '^[a-z0-9][a-z0-9_.-]{0,62}$'),
    status         text NOT NULL CHECK (status IN
        ('ok', 'no_answer', 'needs_clarification', 'denied', 'disabled', 'error')),
    reason_code    text CHECK (reason_code ~ '^[a-z_]{1,40}$'),
    rejection      text CHECK (rejection ~ '^[a-z_]{1,40}$'),
    sql_sha256     text CHECK (sql_sha256 ~ '^[0-9a-f]{64}$'),
    tables         text[] NOT NULL DEFAULT '{}' CHECK (cardinality(tables) <= 128),
    row_count      integer CHECK (row_count >= 0),
    role           text CHECK (role ~ '^[a-z_][a-z0-9_]{0,62}$'),
    duration_ms    integer NOT NULL CHECK (duration_ms >= 0)
);
CREATE INDEX IF NOT EXISTS calls_at ON gateway_audit.calls (at);

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gateway_audit_writer') THEN
        CREATE ROLE gateway_audit_writer LOGIN NOINHERIT CONNECTION LIMIT 10;
    END IF;
END $$;

DO $$
BEGIN
    EXECUTE format('REVOKE TEMP ON DATABASE %I FROM PUBLIC', current_database());
END $$;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA gateway_audit FROM PUBLIC;
REVOKE ALL ON gateway_audit.calls FROM PUBLIC, gateway_audit_writer;
GRANT USAGE ON SCHEMA gateway_audit TO gateway_audit_writer;
GRANT INSERT ON gateway_audit.calls TO gateway_audit_writer;
