# neuron web

The browser application for neuron (ADR 0010). React, Vite, strict TypeScript, Tailwind CSS and
shadcn/ui (copied source; add components from `web/` with `npx shadcn@4.21.0 add <name>`, the
version `.mcp.json` pins, and review the diff). The `shadcn` MCP server in `.mcp.json` lets a coding
agent search and view the registry; it only reads, and the `add` command it suggests says
`shadcn@latest`, so run it with the pinned version instead.

Needs Node from `.nvmrc` and the npm in `package.json` (`packageManager`). Run from the repo root:

    make web-install   # npm ci: installs from the lockfile only
    make web-dev       # open http://localhost:5173 (the one origin the dev Keycloak allows; 127.0.0.1 is refused)
    make web           # format check, lint, typecheck, test, build, npm audit
    make web-e2e       # browser end to end (Chromium); one-time: npx playwright install chromium
    npm --prefix web run e2e:knowledge  # knowledge and companies: needs Postgres, `setup` and the worker
                                        # (the CI job `web-e2e-knowledge` shows the steps);
                                        # use a throwaway database: it leaves a company behind

Rules for this directory:

- Every dependency is an exact version; `.npmrc` turns install scripts off. A new package must be
  at least 90 days old on npm (the `new-dependencies` CI job), and `npm audit` must stay clean.
  An advisory with no fixed release may be ignored with a reason and a review date in
  `.npm-audit-ignore.json` (SECURITY.md, "Dependency Vulnerabilities").
- Model, tool and title text is untrusted: no `dangerouslySetInnerHTML` (lint fails on it).
- The API image does not include this directory (`.dockerignore` is an allowlist).

## Stream client (`src/lib/stream`)

A small typed reader for `POST /v1/agent/stream` and the approval stream (no chat framework):

```ts
import { streamRun, reduceRunState, initialRunState, StreamStartError } from "@/lib/stream";

let state = initialRunState;
try {
  for await (const event of streamRun({ baseUrl, path: "/v1/agent/stream", token, body, signal })) {
    state = reduceRunState(state, event); // token deltas are a preview; `final` replaces them
  }
} catch (error) {
  if (error instanceof StreamStartError) {
    // before the first byte: kind is unauthorized, thread_busy, rate_limited (retryAfterSeconds), ...
  }
}
```

- Once streaming, the iteration always ends with `done`; a broken connection or malformed data
  yields a synthetic `error` first. Aborting `signal` ends it quietly.
- The token goes only in the `Authorization` header, only to `baseUrl`'s origin (a path that
  would change origin is refused), with no cookies and no redirects.
- `src/lib/stream/contract.json` is checked against the server's models by
  `tests/unit/test_web_stream_contract.py`; update both together when the protocol changes.

## Sign-in (`src/lib/auth`)

Authorization Code + PKCE (S256), written out in about 400 lines so each check is testable; no
OAuth library. Against the development Keycloak (`docker compose --profile keycloak up keycloak`,
`make dev-keycloak >> .env`, then `make web-dev`), sign in as `alice` / `dev-only-alice`.
Run the API with `APP_AUTH_MODE=jwt`, as that step sets: in `none` mode it does not know who
signed in, so the knowledge routes answer `401` and the page shows "Your session ended" (#480).

Settings (build time, `web/.env.local`, both optional): `VITE_OIDC_ISSUER` (default
`http://localhost:8180/realms/neuron`; plain HTTP is accepted on loopback only) and
`VITE_OIDC_CLIENT_ID` (default `neuron-web`). The redirect URI is the page origin's root and
must equal the single URI the realm registers.

What it guarantees, each pinned by a test in `src/lib/auth/*.test.ts`:

- `state` and `nonce` are checked; the PKCE verifier never leaves the browser except in the
  token request; an `iss` that names another issuer is refused (RFC 9207).
- The provider's endpoints must be on the issuer's origin; the callback's `code` and `state` are
  removed from the address bar before anything else happens.
- After sign-in the user goes only to a local path (`//host`, `\host`, absolute and `javascript:`
  URLs fall back to `/`).
- The access token lives in a private field only: never in `localStorage`, `sessionStorage`,
  cookies, history, the URL or the console. The refresh token the provider returns is never read.
  `sessionStorage` holds just the one-time transaction across the redirect and it is deleted on
  the callback, whether or not it succeeds.
- Provider error text is never shown; the UI has fixed wording per reason.

**Silent renew works in Chromium against the local Keycloak; other browsers and cross-site hosting
are unproven.** Before the token expires, a hidden frame asks the provider's own session for a new
one (`prompt=none`, no refresh token). A Playwright run (Chromium, app on `localhost:5173`, Keycloak
on `localhost:8180`, the reference CSP) stayed signed in past the 5-minute token lifetime. Both
origins are the same site, so this does not settle third-party cookie blocking when the app and
the provider are on different sites (ADR 0010, open question 2). The reference CSP needs `frame-src
'self'`. Any failure falls back to "Your session ended. Please sign in again", never to storing a
refresh token.

## Chat (`src/features/chat`)

Send, stream, stop, retry and new conversation over `POST /v1/agent/stream`, using the stream
client above. Settings (build time, both optional): `VITE_API_URL` (default `http://127.0.0.1:8000`;
`https` required except on loopback, an origin only) and `VITE_MAX_PROMPT_CHARS` (default 12000,
the server's `APP_MAX_PROMPT_CHARS`; the server stays authoritative).

- The composer mirrors the server's rules: trimmed, at most the limit in code points, no control
  characters except tab and line breaks. Enter sends, Shift+Enter adds a line.
- A paste over 500 characters or 5 lines becomes a "Pasted text" item above the message, sent as
  `pasted_text` (ADR 0020). It can be opened, removed or moved into the message, and shares the
  message's limit. Shorter pastes, dropped text and text inserted
  without a paste event stay in the message. The answer to a paste carries a warning to check its
  links and requests, because the paste may have steered it; later answers do not.
- `token` events are a preview; `final` replaces it. A stopped or broken reply keeps its partial
  text, and Retry resends the same message without duplicating it (a failed run leaves no turn
  on the server, ADR 0005).
- Failures (401, 403, 404, 409 busy or approval pending, 429 with the wait, 5xx, no network, a
  broken stream) each have fixed wording; server and model text is never used for them. A 401
  also ends the local session.
- Assistant text is Markdown rendered as React elements: raw HTML stays literal text, images are
  never loaded, code is text, and only absolute `http(s)` and `mailto` links become links, each in
  a new tab with `noopener` and its real host shown next to the label.
- An `approval_required` reply shows the approval card (see below).

### Approval card

Rendered by `ApprovalCard`, only from the server's validated `approval_required` payload, outside
the Markdown renderer (which cannot produce a button or the card's double border).

- Approve and Reject call `POST /v1/threads/{id}/approvals/{approval_id}/stream` with the ids from
  that payload, validated again before they go into the URL path (an id of `.` or `..` is refused),
  and show the continuation as a new reply. Only the decisions the server offers appear.
- The tool name and arguments are shown in full, with control, zero-width and direction-override
  characters made visible (`[U+202E]`). If they are too long to show in full (4000 characters),
  Approve is disabled and only Reject is offered.
- One decision per approval, however many clicks (a synchronous guard, tested). If the approval
  is gone (`404`: decided in another tab, or expired) the card says so neutrally and does not
  claim a decision. `409`, `401`, a network failure or Stop leave it undecided and decidable.
- "You approved this" / "You rejected this" come from the user's click and the HTTP result, never
  from what the model says next.

## Rating answers (`src/features/chat/FeedbackBar.tsx`)

Each finished answer from this session has "Helpful" and "Not helpful" buttons. A thumbs down asks
for one of the server's fixed reasons (Inaccurate, Not useful, Unsafe, Other) or "No reason"; there is
no free text. It calls `POST /v1/threads/{id}/runs/{run_id}/feedback` and needs `feedback:write`.

- One rating per answer: the server keeps the first, and the page shows the rating the server
  answered with, so a rating made in another tab is shown as it is stored.
- A failure shows a fixed message next to the buttons (permission, gone, or a server problem) and
  never blocks the chat; the buttons stay so the user can try again. Repeated clicks send once.
- No rating is offered on a streaming, stopped or failed answer, or on a loaded answer without a
  `run_id` (a thread stored before the server kept run IDs). Answers loaded from an earlier session
  are rated by the `run_id` the history endpoint returns.

## Conversations (`src/features/threads`)

Below the chat, a list of the user's conversations from `GET /v1/me/threads` (30 per page, "Load
more"), with `PATCH /v1/threads/{id}` to rename and `DELETE /v1/threads/{id}` to delete. Needs
`threads:read`, plus `threads:write` to rename and `threads:delete` to delete.

- **Titles are untrusted.** They come from what the user typed. They are shown as text only, with
  invisible and reordering characters marked (`displaySafe`) and cut at 200 characters.
- **Rename:** Enter saves, Escape cancels. Empty or over-80-character titles are refused before
  sending; if the server refuses one, a fixed message is shown. The title shown after saving is the
  one the server stored. A second Enter while a save is in flight sends nothing more.
- **Delete** takes a second click ("Confirm delete"). Deleting the conversation that is open in the
  chat clears the chat. A conversation that is already gone is dropped from the list.
- **Refresh:** the first page reloads when a reply finishes; a page that arrives after a reload is
  ignored.
- **Open** shows a past conversation (the latest 100 messages, with a notice if there are more) and
  continues it. Tool calls are shown as the server recorded them: used, rejected, or could not run.
  A conversation that ended waiting for a decision gets its approval card back from
  `GET /v1/threads/{id}/approval` (scope `agent:approve`); if that is gone or refused, only a
  "Waiting for approval" notice is shown and nothing can be decided. A card addressed to another
  thread is never shown. Opening is disabled while a reply streams.

## Workspaces (`src/features/workspaces`)

Someone who is in a company (ADR 0023) gets a switcher at the top of the sidebar: their personal
workspace, or one of the companies `GET /v1/me/workspaces` lists (scope `workspaces:read`). Nobody
else sees it. A new browser tab opens in the personal workspace. After a reload, signing in
again opens the last company: its ID, and nothing else, stays in `sessionStorage` until sign-out, and is used only if the
server still lists that company for the person.

- **Every request** of the page goes to the selected company: one `fetch` adds `X-Workspace-Id`, so
  no call can forget it. The server decides whether the person may use that company. When it refuses
  a request because of the role, or the person opens **Company**, the page asks for the role again and
  says if it changed.
- **Switching** mounts the page anew: the conversation, its sources and every list are
  cleared, and a reply still arriving is stopped. A half-written message stays in memory for the
  workspace it was written in, and is never shown in another.
- **Losing access** (`404 workspace_not_found`) moves the person to their personal workspace with a notice.
- On small screens the company's name is shown beside the menu button. "Your data" names the
  workspace it covers, because export and erase cover only that one.
- **Company** (only in a company) shows the person's role and lets them leave. For owners and admins
  it has tabs: People (change roles, remove people), Invitations, Usage and Settings (leave; for
  owners also export and deletion). The page offers only what the person's role allows; the server
  decides. Its lists load again when the person comes back to the browser tab.
- **Data** (`src/features/datasources`, ADR 0024): where owners and admins connect the company's database.
  Shown only while the service has it on. The password is read once from its field, which is
  emptied as it is sent; it is in no state, storage or message. Table and column names are untrusted
  text. `readOnlyLogin.sql` is the script the page offers; an integration test runs it.
- **Invitation links** are `<origin>/#join=<token>`: browsers do not send the part after `#` to any
  server. The link survives signing in, does nothing until the person gives a name and confirms, and
  leaves the address bar once used or dismissed. `e2e/workspaces.spec.ts` runs the whole flow.

## Knowledge (`src/features/knowledge`, in development)

The "Knowledge" page lists the user's knowledge bases and creates, renames and deletes them. Delete
takes two steps and also deletes the base's documents. Creating one says first where its text is
processed (`hosted` or `self_hosted`). It uses `/v1/knowledge/*` and needs `knowledge:read` and
`knowledge:write`; with knowledge off on the server it says so. Names are shown as text.
If loading the list is refused for a while (`429` or `503`), the page says so and tries again
after the server's `Retry-After` (5 seconds without one), at most three times.
Opening a base shows its documents and, above the upload area, where their text is processed.
Files are uploaded by drop or picker, one request each with its own `Idempotency-Key`, and the list
is fetched again every 2 seconds while any document is still queued or being processed.
A web page is added by its `https` address (`POST .../web-pages`, with its own `Idempotency-Key`);
the server's worker fetches it, and it shows no size until then. A refused address stays in the field.
The Sharing tab shares a base with token roles and, in a company, with everyone there (read, or read and edit).
A failed document's `error_code` and an upload refusal's code (quotas included) map to fixed
wording in `messages.ts`; an unknown code gets a general message.

## Your data (`src/features/data`)

The "Your data" page (opened from the nav; the chat stays mounted so a draft survives a visit) uses
the existing `/v1/me/*` routes and needs the scopes `memories:read`, `memories:write`,
`threads:read` and `data:erase` (erase).

- **Your databases:** in the personal workspace, for who has `data:connect` where the operator turned
  the feature on: the same steps as a company's **Data** tab. Export and erase cover them.

- **Memories:** list (paged, shown as text), and delete in two steps. If memory is off on the
  server the page says so.
- **Export:** builds one dated JSON file in the page and hands it to the browser. The API pages
  threads and messages independently and refuses oversized pages, so the page sizes are halved on
  `413`. The file is checked for completeness (every thread has all its messages) and a partial file
  is never offered. Nothing is kept: the text lives in one click handler, the object URL is revoked
  right after the click, and no state, storage or cookie holds it (tested). Requests use
  `cache: "no-store"`. Past 64 MiB the export is refused.
- **Erase:** needs the typed phrase `erase my data`. The user is signed out only if the server
  reports the erase complete; if a conversation was busy and skipped, the page says how many
  and stays signed in so the user can repeat it.

## Modern Web Guidance

`.claude/settings.json` enables Google Chrome's
[Modern Web Guidance](https://developer.chrome.com/docs/modern-web-guidance) plugin for Claude Code,
pinned to the commit of v1.0.5: reviewed guides for HTML, CSS, forms, accessibility and more. Its
skill asks for `npx modern-web-guidance@latest`, which would run whatever was published last, so that
is denied there: run `npx -y modern-web-guidance@1.0.5` instead, and raise both versions together
after looking at the changes. It reports its use to Google unless told not to; `.mwgrc` turns that
off here. Nothing of it is in the app.

## Accessibility (`src/a11y`)

The target is WCAG 2.2 AA for the chat and approval flows (ADR 0010, decision 8).

**Checked automatically.** `axe-core` runs in Vitest on every state of the UI: loading, signed out, expired, sign-in error, the empty chat, a conversation full of markdown (lists, code, links, hostile text), a failed reply, an over-long draft, the approval card (waiting, too long to approve, decided, no longer available), and the data page (memories, none, memory off, confirming a delete, a partial erase). Every one must report no violation at all. The page's real `<title>` and `lang` are taken from `index.html`, so removing either fails the page-level rules. The first run found one real problem (`role="log"` on a `<ul>`, which orphaned the list items), now fixed.

**Keyboard and focus, each pinned by a test:**

- Tab order is: the workspace switcher (if shown), Sign out, Chat, Knowledge, Your data, New conversation, the message box. Enter sends, Shift+Enter adds a line; Approve and Reject work with Enter and Space.
- Clicking Send keeps focus in the message box (the button disables itself while a reply streams, which would strand focus on it).
- When a reply ends, or is stopped, and focus has fallen to the page, it returns to the message box; if the user has moved focus elsewhere it is left alone.
- When an approval card appears it takes focus (its heading), so the user knows a decision is waiting.
- New conversation focuses the message box. In the memories list, Delete moves focus to Confirm, Cancel returns it to Delete, and after a delete it goes to the section heading.
- Failures and outcomes are in `role="alert"` or `role="status"` regions; the message list is a `log`.

**Layout.** Margins and padding shrink below the `sm` breakpoint, button rows wrap, code blocks scroll sideways instead of widening the page, zoom is never disabled, and colours follow the system (`color-scheme: light dark` plus the `prefers-color-scheme` media query).

**Not checked, and why:**

- **Colour contrast.** jsdom has no layout or computed colours, so `color-contrast` is off in the axe run. It needs a browser (Playwright with axe) or a manual pass in light and dark mode. The Knowledge page is the exception: `e2e/knowledge.spec.ts` runs axe, contrast included, in Chromium in both themes.
- **The 360 px layout and dark mode as rendered.** The classes and meta tags are tested; nobody has looked at the page at that width in a real browser.
- **A screen-reader pass.** The issue asks for a manual pass (NVDA, VoiceOver) recorded in the release record. It has not been done. Live-region behaviour (`aria-live`, `role="status"`) is exactly what differs between screen readers and is not something jsdom can show.

**Dependency pins.** `package.json` holds `micromark` at 4.0.2 and `micromark-core-commonmark`
at 2.0.3 (`overrides`). Their next releases (2026-09-26) added a new package,
`micromark-util-edit-map`, first published 31 days before this was written, which fails the
90-day rule. Drop the overrides once that package is older than 90 days (after 2026-12-25) and
the gate (`scripts/check_new_npm_dependencies.py`) passes without them.
