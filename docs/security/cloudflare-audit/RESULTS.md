# Cloudflare security audit results

Newest first. Do not commit the raw reports, and leave out holes that are not fixed yet.

## 2026-12-25: company workspaces and the knowledge code

**No way from one company into another was found.** 33 findings: 0 critical, 1 high, 9 medium and 23
low. All were checked in the code and fixed, with tests, apart from the parts accepted below (#999).

- **Scope:** `src/neuron_agent/` `security`, `persistence`, `api`, `knowledge` and `services`, and
  `web/src/features/workspaces`, at commit `8c4c786a` with the skill at `ff8913ca`.
- **Steps:** every unit, the second check, one round across units, lifecycle, entry points, variants
  and history (recent commits only, because the clone was shallow). 61 agents at medium effort.
- **Left out:** the dependency steps, which other checks cover, and a second round across units.

| Area | What was wrong | Now |
|---|---|---|
| Adding a document | A web page could name an encoding that is very slow to decode (the high one). Large text and CSV files used far too much memory, and pages being added could pass a storage limit | Only web encodings, files are read piece by piece, and a page counts at full size until it is stored |
| Questions about tables | One SQL function call could run past the 5-second limit, and long results held up everyone's requests | Such a call is refused, and the work is bounded |
| Shared worker, re-index and reranker | One user could delay or stop them for everyone | Work is shared fairly, and one person's failures affect only them |
| Companies | A removed member could come back with an older link, and links could be made without end | A new link is needed, and there is a daily limit |
| Runs and threads | Closing a run early made it almost free, and an approval could be used again after its run was cut off | At least the reserved tokens are charged, and an approval works once |
| API and deployment | Slow clients and one user's flood could block others, and a server with no settings served everyone without a login | Transfers must keep moving, floods stop in memory, and `APP_AUTH_MODE` must be set |

Four more reports were refuted by the second check. Checking the audit's notes by hand showed one more
problem: the clean-up of expired notes stopped after 100 users. Reviewing the fixes with the
`security-reviewer` agent found gaps in four of the six sets, which were closed before merging.

**Accepted:**

- A document that is deleted while it is being parsed is still parsed to the end, but not embedded.
- Ended invitation links stay in the table. The daily limit bounds how fast it grows.
- `setup` only warns about a former database role. The operator removes it (`OPERATIONS.md`).
