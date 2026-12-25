# Threat model: workspaces

Status: **released in v1.5.0, off by default** (`APP_WORKSPACES_ENABLED`), rechecked 2026-12-25 for WS-04.05. For
[ADR 0023](../decisions/0023-workspaces.md); extends [`threat-model.md`](threat-model.md). Each control names the
tests that cover it, except T20, which is an operator's rule.

**What we protect:** one company's data from another, a member's private data from colleagues and admins,
and a personal workspace from everyone.

**Attackers:** a member of another company; a colleague or admin; a removed member; someone holding a
leaked invitation link; a document that carries instructions for the model.

**Trusted:** the operator, Postgres and the identity provider. An attacker who controls one of these is out of scope.

## Threats

| # | Attack | Control | Story |
| --- | --- | --- | --- |
| T1 | Send another company's ID in `X-Workspace-Id` | Membership read on every request; same 404 for unknown and foreign. Tests: `test_every_route_refuses_a_workspace_the_caller_may_not_use`, `test_a_malformed_id_gets_the_same_404_and_is_not_logged`, `test_another_person_cannot_name_the_company`, `test_membership_is_read_afresh_and_only_for_active_members` | WS-01.03 |
| T2 | Use another workspace's thread, base, document, chunk or approval ID (IDOR/BOLA) | Member key for private data; workspace filter and RLS for bases. Tests: `test_every_route_has_an_attack`, `test_no_route_reaches_data_from_another_workspace`, `test_a_base_is_an_unknown_id_in_its_owners_other_workspaces` | WS-02.01, WS-02.02 |
| T3 | **Two companies both use the role `finance`** | A role grant counts only inside the base's workspace. Test: `test_a_role_shares_only_inside_the_bases_own_company` | WS-02.02 |
| T4 | Work on in company A with a chat opened in B | The member key differs in each workspace, so the ownership check answers 404 for reading, resuming and approving. Tests: `test_a_chat_is_found_only_in_the_workspace_it_was_made_in`, `test_no_route_reaches_data_from_another_workspace` | WS-02.01 |
| T5 | A pooled connection keeps the last caller's workspace | Set per transaction; nothing set means no company base; tested by reusing one connection. Test: `test_one_connection_serves_workspaces_in_turn_and_carries_nothing_over` | WS-02.06 |
| T6 | A developer forgets a filter, policy or route | RLS behind the filter on bases; the suite fails on a route or tool without a case. Tests: `test_every_route_has_an_attack`, `test_which_shipped_tools_work_in_a_company_is_a_reviewed_list`, `test_the_app_role_sees_only_the_company_it_sets_and_for_one_transaction` | WS-02.06 |
| T7 | The database role skips RLS | Startup refuses an owner, superuser or `BYPASSRLS` role. Tests: `test_start_up_needs_the_workers_policy_with_companies_on_and_an_app_role_rls_binds`, `test_production_start_up_fails_closed_on_an_overprivileged_role`, `test_setup_and_start_up_check_the_database_role_outside_production` | WS-01.02 |
| T8 | Background job run for the wrong workspace | Taken from the document's row, never from the job. Test: `test_the_workers_jobs_do_the_same_for_a_companys_bases` | WS-02.02 |
| T9 | Memory or cache answers for another workspace | Both are filed under the member key. Tests: `test_the_memory_tools_use_the_workspace_the_run_is_in`, `test_one_owners_query_is_never_a_cache_hit_for_another` | WS-02.03 |
| T10 | Prompt injection asks a tool for another company's data | Tools take the workspace from trusted context only; the model has no such argument. Test: `test_no_tool_reaches_another_workspace` | WS-02.02, WS-02.06 |
| T11 | Company data leaves through MCP, the Data Gateway or Agent Server | Refused in company workspaces. Tests: `test_an_unmarked_tool_neither_shows_nor_runs_in_a_company`, `test_which_shipped_tools_work_in_a_company_is_a_reviewed_list`, `test_a_request_for_a_company_is_refused_not_served_as_personal` | WS-02.05 |
| T12 | An admin reads members' private chats | No route or role allows it. Test: `test_an_admin_cannot_reach_a_members_private_chats` | WS-03.02 |
| T13 | A member makes themselves admin | Nobody grants above their own role; token permission also needed; audited. Tests: `test_who_may_give_which_role`, `test_the_role_and_the_tokens_permission_must_both_allow_it` | WS-03.02 |
| T14 | A removed member keeps access | Checked at each request and at each tool call. Tests: `test_who_may_remove_whom`, `test_a_run_in_progress_loses_the_company_at_its_next_call` | WS-02.03, WS-03.02 |
| T15 | Invitation link guessed, leaked or reused | Random, hashed, used once, 24 hours, revocable, rate limited, never Owner. Tests: `test_postgres_workspace_invitations.py`, `test_postgres_workspace_join.py` | WS-03.03 |
| T21 | A removed admin rejoins with an unused link, or a link changes a member's role | Links die with the sender's role, checked again on use; one made before someone's removal does not let them back; never change an existing member. Tests: `test_links_end_with_their_senders_role`, `test_a_removed_member_cannot_come_back_with_a_link_from_before`, `test_a_link_never_changes_a_member_and_stays_usable` | WS-03.03 |
| T22 | A purge or re-index job cannot see company bases and leaves or loses their data | All-rows policy for the worker role; each job tested with company data. Tests: `test_only_the_worker_role_sees_every_company_and_a_renamed_one_takes_over`, `test_the_workers_jobs_do_the_same_for_a_companys_bases` | WS-02.02 |
| T23 | A client left in company mode saves to the personal workspace | An ID is never ignored: 404 when the feature is off or access is gone. Tests: `test_a_workspace_is_never_ignored_while_the_feature_is_off`, `test_removal_counts_from_the_next_request` | WS-01.03 |
| T25 | Code forgets the workspace and files company work as personal | One required caller object, no default key. Tests: `test_a_run_carries_the_verified_workspace_and_hides_its_key`, `test_runs_and_tokens_are_counted_per_workspace`, `test_titles_and_ratings_are_filed_under_the_member_key` | WS-01.03 |
| T26 | A removed member's data can no longer be found to delete | Member key kept, and looked at again by every run. Test: `test_what_a_leaver_kept_private_goes_after_30_days` | WS-03.02 |
| T24 | Rotating the identity key orphans every member | Refused while a company exists. Test: `test_the_identity_key_cannot_be_rotated_while_a_company_exists` | WS-01.02 |
| T16 | A user acts in the wrong workspace by mistake | Current workspace always visible; screen cleared on switching. Tests: `web/src/SignedInView.workspaces.test.tsx` | WS-03.05 |
| T17 | One company uses all the capacity | Limits per workspace beside limits per user. Tests: `test_members_share_the_companys_runs_and_free_them`, `test_members_share_the_companys_storage_and_nobody_else_does`, `test_members_share_the_company_budget_and_nobody_else_does` | WS-04.01 |
| T18 | Deletion misses files or rows, or removes another company's | Exact IDs, never name prefixes; every column of every table searched after deletion. Test: `test_nothing_of_the_company_remains_and_the_rest_is_untouched` | WS-04.03 |
| T19 | Logs or errors reveal other companies | IDs only, never names or content; same error for missing and foreign. Tests: `test_logs_and_audit_events_name_only_the_verified_workspace`, `test_the_workers_job_logs_name_the_company` | WS-02.04 |
| T20 | Rolling back to an older version mixes data | The runbook forbids it once a company exists (`OPERATIONS.md`) | WS-04.05 |
| T27 | Someone who is not an owner deletes the company, or an owner does by mistake | An active owner, the typed name, 30 days in which an operator can undo it. Tests: `test_an_owner_closes_the_company_with_its_typed_name`, `test_a_deletion_can_be_undone_only_while_it_waits_and_an_owner_is_left` | WS-04.03 |
| T28 | An attacker with the app's database role reopens a suspended company, or skips the 30 days | Triggers refuse it. Tests: `test_the_app_role_cannot_reopen_close_or_backdate_a_company`, `test_nothing_of_the_company_remains_and_the_rest_is_untouched` | WS-04.03 |
| T29 | An export shows an owner what is private | Only shared bases the owner can read; the others are counted. Tests: `test_an_owner_exports_people_and_shared_knowledge_and_nothing_private`, `test_nobody_else_can` | WS-04.04 |

## Risks we accept

| Risk | Why |
| --- | --- |
| Private data has only the ownership check, no RLS | As today; LangGraph owns those tables. Tested first |
| A run already answering when its user is removed may finish | It can read nothing more through tools |
| A leaked invitation works for anyone who can sign in, until used, revoked or expired | No email is stored to compare with. Joining is audited and shown in the member list |
| A stolen access token works until it expires | Existing limit (ADR 0006); removing the member still blocks the company workspace |
| Search timing may hint at the size of other tenants' data in the shared index | Small sets are scanned exactly; partition if measurements show a need |
| Unique and foreign key checks ignore RLS, so an error could confirm that a value exists | IDs are random, and errors are fixed codes |
| An attacker with the app's database role can still delete chats and mark bases as deleted | As in a personal workspace; the triggers protect only what an operator or an owner decided |
| In a company of two, usage totals show an admin the other person's share | ADR 0023 decision 7 allows totals |
