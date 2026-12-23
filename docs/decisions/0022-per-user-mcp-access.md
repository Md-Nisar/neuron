# ADR 0022: Per-user access for MCP tools

## Status

Accepted (2026-12-23). The owner asked for the feature and left the design to Claude Code; the owner
has not reviewed this ADR yet. Built, off unless a server is set to `"auth": "user"`. Amends ADR 0009
decision 5, which sent one operator token for everyone.

## Context

Every user reaches an MCP server with the operator's token, so the server cannot tell users apart
and cannot apply their permissions. That rules out business tools whose data differs per user. The
security review of 2026-10-30 (R3) and the strategy study (M10) both ask for a token exchange at the
identity provider. Forwarding the user's own token is not an option: the MCP specification forbids
it, and the server could then act as the user at Neuron.

## Decision

1. **Exchange, never forward.** For a server with `"auth": "user"`, each call first exchanges the
   caller's verified token at the identity provider (RFC 8693) for one that only this server accepts.
   Neuron authenticates as its own confidential client (`APP_MCP_TOKEN_EXCHANGE_*`).
2. **The result is checked.** Neuron verifies its signature, issuer and expiry. Its only audience must be the server's configured one, and its subject
   the caller. A wider token is refused, because a server could use it at Neuron or elsewhere. Neuron's
   own audience, and one shared by two servers, are refused at start-up.
3. **Nothing is kept.** No refresh token, no store, no cache. A user disabled at the identity
   provider loses access at the next call. The caller's token stays in the request's runtime
   context, never in graph state, a checkpoint or a log, and only when the feature is on. The token
   sent to a server is removed from its reply, in case the server echoes it.
4. **One connection per call.** The token belongs to the HTTP client, so a kept client could carry
   one user's access into another's call. Servers with an operator token keep theirs.
5. **It fails closed.** Without a usable token the server is not called, the model is told so, and
   `mcp_user_access_denied` is audited. The exchange gets half the tool's time, so a stalled
   identity provider ends the same way. There is no fallback to an operator token.
6. **The tool list is read as Neuron itself** (client credentials), since nobody is signed in at
   start-up. Pins, scopes, approval and taint rules (ADR 0009) are unchanged.

## What this does not do

- It needs an identity provider that both Neuron and the server trust. A service with its own sign-in
  (GitHub, Slack) needs each user to connect an account, with stored tokens and an ADR of their own.
- It does not make the server check permissions: the server must validate the token and apply them.
- A run longer than the caller's token loses access when the token expires.
- Agent Server has no caller token to exchange, so these tools are refused there.
- Only JWT access tokens work, because an opaque token's audience cannot be checked.
- Each call costs one more request and a new connection.

## Alternatives

- **An assertion signed by Neuron,** as for the Data Gateway (ADR 0016). Every server would have to
  trust Neuron as an issuer, and a stolen key could act as anyone.
- **MCP's enterprise-managed authorization (ID-JAG).** The direction to go once the identity provider
  supports it; the study could not confirm that Keycloak does. The exchange is one class to replace.
- **Caching exchanged tokens.** Saves a request, but keeps users' tokens in memory and delays the
  effect of disabling a user. Add it only if the delay is measured to matter.

## Evidence

Run against Keycloak 26.8.1 with the development realm and the setup in `OPERATIONS.md`: two users
each acted as themselves, the server never saw a token meant for Neuron, a token taken from the
server got 401 at Neuron, and a user disabled in Keycloak was refused at once. The automated tests
use a stand-in identity provider (`tests/security/test_mcp_user_access.py`).
