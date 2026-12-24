# Threat model: workspaces

Status: **Design, nothing built**, 2026-12-24. For [ADR 0023](../decisions/0023-workspaces.md); extends
[`threat-model.md`](threat-model.md). Every control below is *planned*. The story named beside it must
add the test, and this file then names that test.

**What we protect:** one company's data from another, a member's private data from colleagues and admins,
and a personal workspace from everyone.

**Attackers:** a member of another company; a colleague or admin; a removed member; someone holding a
leaked invitation link; a document that carries instructions for the model.

**Trusted:** the operator, Postgres and the identity provider. An attacker who controls one of these is out of scope.

## Threats

| # | Attack | Control | Story |
| --- | --- | --- | --- |
| T1 | Send another company's ID in `X-Workspace-Id` | Membership read on every request; same 404 for unknown and foreign | WS-01.03 |
| T2 | Use another workspace's thread, base, document, chunk or approval ID (IDOR/BOLA) | Member key for private data; workspace filter and RLS for bases | WS-02.01, WS-02.02 |
| T3 | **Two companies both use the role `finance`** | A role grant counts only inside the base's workspace | WS-02.02 |
| T4 | Work on in company A with a chat opened in B | The member key differs in each workspace, so the ownership check answers 404 for reading, resuming and approving | WS-02.01 |
| T5 | A pooled connection keeps the last caller's workspace | Set per transaction; nothing set means no company base; tested by reusing one connection | WS-02.06 |
| T6 | A developer forgets a filter, policy or route | RLS behind the filter on bases; the suite fails on a route or tool without a case | WS-02.06 |
| T7 | The database role skips RLS | Startup refuses an owner, superuser or `BYPASSRLS` role | WS-01.02 |
| T8 | Background job run for the wrong workspace | Taken from the document's row, never from the job | WS-02.02 |
| T9 | Memory or cache answers for another workspace | Both are filed under the member key | WS-02.03 |
| T10 | Prompt injection asks a tool for another company's data | Tools take the workspace from trusted context only; the model has no such argument | WS-02.02, WS-02.06 |
| T11 | Company data leaves through MCP, the Data Gateway or Agent Server | Refused in company workspaces | WS-02.05 |
| T12 | An admin reads members' private chats | No route or role allows it. Test: `test_an_admin_cannot_reach_a_members_private_chats` | WS-03.02 |
| T13 | A member makes themselves admin | Nobody grants above their own role; token permission also needed; audited. Test: `test_who_may_give_which_role` | WS-03.02 |
| T14 | A removed member keeps access | Checked at each request and at each tool call. Tests: `test_who_may_remove_whom`, `test_a_run_in_progress_loses_the_company_at_its_next_call` | WS-02.03, WS-03.02 |
| T15 | Invitation link guessed, leaked or reused | Random, hashed, used once, 24 hours, revocable, rate limited, never Owner. Tests: `test_postgres_workspace_invitations.py`, `test_postgres_workspace_join.py` | WS-03.03 |
| T21 | A removed admin rejoins with an unused link, or a link changes a member's role | Links die with the sender's role, checked again on use; never change an existing member. Tests: `test_links_end_with_their_senders_role`, `test_a_link_never_changes_a_member_and_stays_usable` | WS-03.03 |
| T22 | A purge or re-index job cannot see company bases and leaves or loses their data | All-rows policy for the worker role; each job tested with company data | WS-02.02 |
| T23 | A client left in company mode saves to the personal workspace | An ID is never ignored: 404 when the feature is off or access is gone | WS-01.03 |
| T25 | Code forgets the workspace and files company work as personal | One required caller object, no default key | WS-01.03 |
| T26 | A removed member's data can no longer be found to delete | Member key kept, and looked at again by every run. Test: `test_what_a_leaver_kept_private_goes_after_30_days` | WS-03.02 |
| T24 | Rotating the identity key orphans every member | Refused while a company exists | WS-01.02 |
| T16 | A user acts in the wrong workspace by mistake | Current workspace always visible; screen cleared on switching | WS-03.05 |
| T17 | One company uses all the capacity | Limits per workspace beside limits per user | WS-04.01 |
| T18 | Deletion misses files or rows, or removes another company's | Exact IDs, never name prefixes; a check after deletion | WS-04.03 |
| T19 | Logs or errors reveal other companies | IDs only, never names or content; same error for missing and foreign | WS-02.04 |
| T20 | Rolling back to an older version mixes data | The runbook forbids it once a company exists; rehearsed | WS-04.05 |

## Risks we accept

| Risk | Why |
| --- | --- |
| Private data has only the ownership check, no RLS | As today; LangGraph owns those tables. Tested first |
| A run already answering when its user is removed may finish | It can read nothing more through tools |
| A leaked invitation works for anyone who can sign in, until used, revoked or expired | No email is stored to compare with. Joining is audited and shown in the member list |
| A stolen access token works until it expires | Existing limit (ADR 0006); removing the member still blocks the company workspace |
| Search timing may hint at the size of other tenants' data in the shared index | Small sets are scanned exactly; partition if measurements show a need |
| Unique and foreign key checks ignore RLS, so an error could confirm that a value exists | IDs are random, and errors are fixed codes |
