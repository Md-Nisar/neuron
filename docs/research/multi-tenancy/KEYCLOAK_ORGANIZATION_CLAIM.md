# Keycloak's `organization` claim (WS-00.03, #900)

Measured 2026-12-25 on the pinned Keycloak 26.8.1 (`docker-compose.reference.yml`), in a throwaway realm with
organizations on and two of them, `acme` and `globex`. Input to WS-E05 (SSO); nothing is decided here.

## The claim in the access token

| Scope asked for | In no organization | In one (`acme`) | In two |
|---|---|---|---|
| none | absent | absent | absent |
| `organization` | absent | `["acme"]` | **absent** |
| `organization:*` | absent | `["acme"]` | `["globex", "acme"]` |
| `organization:acme` | absent | `["acme"]` | `["acme"]` |

**The ID is not in the claim by default.** With `addOrganizationId` on in the scope's mapper, and its JSON type
set to `JSON`, the claim becomes an object:

```json
{"acme": {"id": "a7a6a907-e3da-4154-9be0-20518252b352"}}
```

## Is the ID stable?

- Renaming the organization kept the ID. Keycloak refused to change the alias ("Cannot change the alias").
- After `acme` was deleted and created again with the same alias, **the ID was different**.

## What this means for WS-E05

- **Match on the ID, never on the alias.** Whoever creates `acme` after it was deleted would otherwise enter the old
  company. A deployment must turn on `addOrganizationId`; a claim that is a list of names must be refused.
- **A missing claim is not proof that someone left.** A person in two organizations gets none with the
  plain `organization` scope. So a missing claim must never remove a member.
- Order means nothing in the two-organization claim.

## Not checked

Tokens came from the password grant. In a browser login, Keycloak may ask a person in two organizations to choose
one. That, SCIM, and login through a company's own identity provider belong to WS-E05.
