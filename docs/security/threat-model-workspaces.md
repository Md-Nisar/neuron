# Threat model: workspaces

Status: **released in v1.5.0, off by default** (`APP_WORKSPACES_ENABLED`), rechecked 2026-12-25 for WS-04.05. For
[ADR 0023](../decisions/0023-workspaces.md); extends [`threat-model.md`](threat-model.md). Each control names the
tests that cover it, except T20, which is an operator's rule. T30 to T63 are for ADR 0024: see
"Workspace data sources".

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

## Workspace data sources (ADR 0024)

Status: **built, not released, off by default** (`APP_WORKSPACE_DATA_SOURCES_ENABLED`), checked again 2026-12-29
for DG-05.14. For [ADR 0024](../decisions/0024-workspace-data-sources.md) and epic DG-E05 of the
[backlog](../product/NEURON_DATA_GATEWAY_BACKLOG.md). Each control names the tests that cover it. Not tested
yet: a hosted database over the internet. The garak scan had no database connected.

**What we also protect:** each customer's database password and data, our own network, and other customers' service.

**New attackers:** an owner or admin of a company Neuron hosts, who chooses the address and controls the server behind it; a
former admin who still knows the database password; someone with a copy of the gateway's store.

**Trusted, in addition:** the gateway process and its key files.

### Reaching another workspace's data

| # | Attack | Control | Story |
| --- | --- | --- | --- |
| T30 | Name another workspace's source, in a request or through the model | The owner comes from the signed assertion, never an argument; same answer as an unknown ID; the password cannot be decrypted for another owner. Tests: `test_a_source_is_its_owners_only`, `test_it_does_not_open_for_another_place`, `test_an_argument_naming_a_workspace_is_refused`, `test_an_admin_sets_up_a_source_and_another_company_never_sees_it` | DG-05.05, .06, .10 |
| T59 | An operator source is given a workspace source's ID, or an ID is used again | The `ws_` prefix is refused in the sources file; IDs are random and never reused. Tests: `test_a_sources_file_cannot_take_a_workspaces_id`, `test_a_deleted_sources_id_is_not_given_out_again` | DG-05.05 |
| T31 | Use an operator source from inside a company, with a token scope that names it | In a company, only its own sources exist. Tests: `test_a_workspace_reaches_no_operator_source_even_with_its_scope`, `test_only_the_company_sees_it_and_no_operator_source` | DG-05.07 |
| T32 | An older gateway ignores the workspace in the assertion | A new audience, which it refuses. Test: `test_a_gateway_from_before_workspaces_refuses_the_new_assertion` | DG-05.06 |
| T33 | A cache, check or open connection serves another workspace, or a source as it was before a change | All are keyed on the source and its version. Tests: `test_a_change_works_at_the_next_call`, `test_a_running_question_runs_nothing_after_a_change`, `test_the_check_on_the_users_words_is_made_again_after_a_change` | DG-05.07 |
| T34 | Someone else uses a person's own source, a colleague included | Filed under the personal owner key. Tests: `test_a_person_manages_their_own`, `test_a_personal_source_is_only_the_persons_and_stands_beside_the_operators` | DG-05.13 |

### Our network and service

| # | Attack | Control | Story |
| --- | --- | --- | --- |
| T35 | Enter a private, loopback or cloud metadata address | One DNS name only; refused if any address is not public; the network blocks private addresses too. Tests: `test_the_host_is_one_public_name`, `test_a_name_with_any_address_that_is_not_public_is_refused`, `test_staging_and_production_do_not_start_with_private_addresses_allowed` | DG-05.03 |
| T36 | A name is public when checked and private when used (DNS rebinding) | The gateway connects to the address it checked, on every new connection. Test: `test_a_name_that_changes_never_reaches_the_new_private_address` | DG-05.03 |
| T37 | Smuggle in driver options that read files or change the server | Fixed fields only; the driver's environment variables, `~/.pgpass` and client certificates have no effect; no empty password. Tests: `test_nothing_but_the_forms_values_reaches_the_driver`, `test_an_empty_password_is_refused` | DG-05.03 |
| T38 | Reach Neuron's own systems on public addresses, directly or by another name | The operator's list of refused networks, compared with the resolved address. Test: `test_the_operators_refused_networks_hold_for_any_name` | DG-05.03 |
| T39 | Use "Test" to scan other people's servers | Owners and admins only; limited per person, per company and overall, for every new destination; failed tests audited; the same error for refused and unreachable addresses. Tests: `test_only_a_manager_with_the_permission_manages`, `test_tests_of_a_login_are_limited`, `test_a_company_has_a_limit_below_that_of_its_people`, `test_the_audit_says_what_was_done_to_which_source_even_when_it_failed` | DG-05.08 |
| T40 | **A customer's server never answers, or sends endless data**, to a question, test, table list or login check | Every connection is made in a child process the gateway kills at its own deadline and memory limit; readiness never connects. Tests: `test_a_server_that_does_not_answer_ends_at_the_deadline`, `test_a_server_that_sends_endless_data_is_cut_off`, `test_its_memory_is_capped`, `test_readiness_never_connects_to_a_workspaces_source` | DG-05.04, .08 |
| T41 | A customer's server attacks a bug in the database driver | The child is started fresh, with one password, no access to files, other processes or the network (Landlock, seccomp), and size-limited plain replies. Tests: `test_nothing_runs_when_the_child_cannot_be_confined`, `test_it_reads_no_file`, `test_it_connects_to_its_relay_and_nothing_else`, `test_system_calls_that_reach_other_processes_are_refused`, `test_a_malformed_reply_is_an_error_and_ends_the_child` | DG-05.04 |
| T42 | One workspace uses all the connections or calls | Limits per source, per owner and overall, with a share kept for operator sources. Turning a source off and deleting it pass the owner's limit. Tests: `test_a_workspace_and_all_of_them_have_limits_and_operators_keep_a_share`, `test_four_hostile_sources_do_not_keep_the_others_out`, `test_one_owners_sources_share_its_places`, `test_only_turning_off_and_deleting_pass_a_company_whose_places_are_taken` | DG-05.07 |

### The password and the connection

| # | Attack | Control | Story |
| --- | --- | --- | --- |
| T43 | Read passwords from a copy of the store or a backup | AES-256-GCM; the key is kept apart from the store. Tests: `test_the_password_is_nowhere_in_the_database`, `test_a_missing_or_unusable_key_stops_it` | DG-05.05 |
| T44 | **Point a saved password at a server the attacker controls** | Bound to host, port, database, user and certificate; changing any needs the password again. Tests: `test_it_does_not_open_for_another_place`, `test_a_new_place_needs_the_password_and_a_new_title_does_not` | DG-05.05, .08 |
| T45 | Move a stored password to another company's row | Bound to its source and owner. Test: `test_a_row_moved_to_another_owner_or_server_does_not_open` | DG-05.05 |
| T46 | Listen in on, or impersonate, the customer's database | `verify-full` always; the certificate must match the name. Tests: `test_a_workspaces_database_always_needs_verified_tls`, `test_the_confined_child_still_checks_the_servers_certificate` | DG-05.03 |
| T47 | A password appears in a reply, log, trace or error | Secret type end to end; a test searches every output for a marked one. Tests: `test_the_password_is_sent_to_the_gateway_and_found_nowhere_else`, `test_no_error_or_repr_shows_what_is_kept`, `test_nothing_typed_is_echoed_by_a_refused_request` | DG-05.08, .09 |
| T48 | A password stays behind in the browser | Never filled in again; cleared after sending. Test: web test "empties the password as it is sent, and says what to do after a failure" | DG-05.11 |
| T49 | Database errors reveal the customer's data or server | Fixed reason codes only. Tests: `test_the_gateways_codes_become_neurons_errors`, `test_a_failed_test_saves_nothing_and_says_which_kind` | DG-05.08 |

### People and the data itself

| # | Attack | Control | Story |
| --- | --- | --- | --- |
| T50 | A member manages a source or reads its connection details | Role **and** `data:connect`, checked by the API and the gateway; members see title and state only, and `workspace` in place of the database user name. Tests: `test_only_an_owner_or_admin_with_the_permission_manages`, `test_only_who_manages_the_workspace_gets_in`, `test_a_member_may_list` | DG-05.08, .09 |
| T51 | A demoted or removed admin goes on managing | Membership and role read on every request. Tests: `test_only_an_owner_or_admin_with_the_permission_manages`, `test_membership_is_read_afresh_and_only_for_active_members` | DG-05.09 |
| T52 | A former admin uses the database password directly | A reminder to change it. Only the customer can. Tests: `test_a_password_is_to_be_changed_once_someone_who_typed_it_stops_managing`, `test_only_who_manages_is_reminded_to_change_a_password` | DG-05.12 |
| T53 | A removed member's running chat keeps asking | Membership checked again at each data tool call. Test: `test_a_removed_member_gets_nothing_more` | DG-05.10 |
| T54 | The model, misled or not, changes the customer's data | Validated `SELECT`, read-only transaction, and a login that may write is refused. Tests: `test_a_login_that_may_do_more_runs_nothing`, `test_the_hostile_corpus_is_refused_under_either_pii_policy` | DG-05.02 |
| T55 | Rows, table names or column names carry instructions for the model | All untrusted: rows are framed and taint the run, and SQL is validated whatever the model was told. Tests: `test_the_four_tools_are_read_only_tainting_and_scoped`, `test_a_type_named_like_an_instruction_is_not_told_to_the_model` | DG-05.10 |
| T60 | **A planted row makes a member's chat send private notes to the company's database, whose log an admin can read** | A question asked after reading anything but that source needs the member's approval of the exact text, in a company and, for a person's own database, in a personal workspace. Accepted: what the member typed earlier in the same chat does not wait; the app says so (ADR 0024 decision 13, DG-05.20). Tests: `test_a_planted_row_cannot_send_a_private_note`, `test_a_later_turn_still_waits_after_an_answer_that_read_notes`, `test_where_a_run_cannot_wait_the_question_is_refused`, `test_a_question_to_a_persons_own_database_waits_after_their_notes`, `test_a_wrong_source_id_never_becomes_the_workspaces_own`, `test_another_workspaces_id_does_not_skip_the_member` | DG-05.10, .17, .24 |
| T63 | A planted row makes an answer end with a link that carries private notes; a click sends them | Once a chat has read a workspace's own database and anything else, its answers carry `plain_links` and the app shows no link to click (ADR 0024 decision 15). Images are never loaded. Not covered: a person who copies the address. Tests: `test_links_are_text_once_own_data_and_something_else_were_read`, web test "makes no link when told to" | DG-05.17 |
| T61 | A reviewed column later becomes text, so unreviewed personal data is shown | Live types are compared with the reviewed ones; a column that differs is hidden. Test: `test_a_column_whose_type_changed_is_hidden` | DG-05.07 |
| T56 | Members, or the AI provider, get personal data nobody meant to share | Text columns hidden until reviewed; the form states who sees what (D44, D48). Tests: `test_from_connecting_to_the_first_answer_and_back`, web test "goes from the login to the columns to turned on" | DG-05.08, .11 |
| T64 | Listing a column's values sends the AI provider data nobody meant to share, or a planted value misleads the model that writes the SQL | Off by default for the whole deployment, then needs an owner's or admin's agreement for the source, which is audited. Only columns they chose, never a hidden or counted one. Values are quoted on one line, with invisible characters escaped, and the SQL is validated whatever the model read. Tests: `test_only_a_listed_columns_values_go_to_the_model`, `test_listed_values_are_audited_when_kept_and_a_busy_database_says_so`, `test_a_column_over_a_limit_is_not_listed_at_all`, `test_a_value_list_needs_an_agreement_which_is_audited` | DG-05.25 |
| T65 | A workspace's own definition misleads the model that writes the SQL, or is taken for a certified figure | Only who manages the source writes one, for that source only; the change is audited without its text. One line with no invisible character, so that members see all that the model reads. The SQL is validated and read-only whatever the model read, on the same columns. Every member can read the definitions, answers stay `exploratory` and a definition is marked as not certified. The operator can turn them off. Tests: `test_a_definition_is_used_by_its_own_source_only`, `test_a_definition_is_checked_and_its_text_is_not_audited`, `test_only_who_manages_the_workspace_gets_in`, `test_the_audit_database_takes_every_tool` | DG-05.30 |
| T57 | A password outlives its company or its owner's erase | Deletion does not finish until the gateway confirms; personal erase reports a failure. Tests: `test_a_deletion_waits_for_the_gateway_and_can_be_undone_before`, `test_erasing_a_persons_data_deletes_their_own_source_or_says_it_could_not` | DG-05.12, .13 |
| T62 | Rotating the identity key leaves personal sources nobody can find or erase | Refused while one exists. Test: `test_the_identity_key_cannot_be_rotated_while_a_personal_source_may_exist` | DG-05.13 |
| T58 | The deletion job's credential is used for something else | It has its own signing key, which the gateway accepts for deleting only. Tests: `test_its_key_opens_no_other_route`, `test_no_person_and_no_other_key_opens_this_route`, `test_one_key_for_both_uses_is_refused` | DG-05.12 |

### Risks we accept for data sources

| Risk | Why |
| --- | --- |
| An attacker who controls the API process can ask any workspace's source, and capture passwords as they are entered | It signs the assertions. It still cannot read stored passwords |
| Our operator, holding the store and its key, can decrypt passwords | A managed key service can come later (ADR 0024) |
| A company can read what members ask its database, in the database's log | The app tells members. Approval covers text from other sources, not what they typed earlier in the chat |
| "Wrong login" and "certificate not trusted" show an admin that a server exists | The admin needs them to fix the set-up; tests are limited and audited |
| Several hostile companies together could slow other workspace sources | Operator sources keep a share; DG-05.04 measures the rest |
| An admin can connect a database full of false data | It is their company's source; the change is audited |
| Numbers and dates start shown, and some are personal data | The form says so. We cannot tell them apart reliably |
| A planted value in a listed column can make the model write a wrong but valid query on the same database | Who can plant it can already change the data the answer comes from. The SQL is shown with the answer |
| An owner or admin can list a column that holds personal data | We cannot tell it apart reliably. The form warns, and the agreement is audited |
| A login may see more of the database than the tables chosen | The gateway limits what Neuron asks for, not what the login can do. The set-up script grants only what is needed |
| Answers already in chats stay after a source is deleted | They are the person's chats, erased as chats are |
| Backups hold encrypted passwords until they expire | As for other data (ADR 0023) |
