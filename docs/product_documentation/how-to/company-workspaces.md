# How-To: Work Together in a Company Workspace

> **Document ID:** DOC-HOW-008  
> **Diátaxis Mode:** How-To Guide (Task-Oriented)  
> **Audience:** Company owners, admins and members (sections 1 to 6); operators (section 7); developers (section 8)  
> **Code Traceability:** `src/neuron_agent/persistence/workspaces.py`, `web/src/features/workspaces/`, ADR 0023

Company workspaces are new in v1.5.0 and off by default.

---

## 1. What a company workspace is

Everyone has a **personal workspace**. Someone who joins a company also has a **company workspace**, and
can be in several companies. Chats, memories and knowledge bases stay in the workspace they were made in.

- **Private stays private.** Colleagues, admins and owners included, cannot read your chats, your memories
  or a knowledge base you have not shared. The operator who runs the service has access to the database.
- **Sharing is a choice.** A new knowledge base is yours alone until you share it.
- **The company sees totals, not people.** Owners and admins see what the company uses together, never
  who used it or for what.

### Who may do what

| | Owner | Admin | Member |
| :--- | :---: | :---: | :---: |
| Chat, and create and share their own knowledge bases | Yes | Yes | Yes |
| Leave the company (its last owner cannot) | Yes | Yes | Yes |
| See the list of people and the company's usage | Yes | Yes | No |
| Create and cancel invitation links | Yes | Yes | No |
| Change roles and remove people | Everyone | Admins and members | No |
| Make someone an owner | Yes | No | No |
| Manage knowledge bases shared with everyone | Yes | Yes | No |
| Export the company | Yes | No | No |
| Delete the company | Yes | No | No |

Only its creator can delete a shared knowledge base.

---

## 2. Join a company

1. Open the link you were sent, and sign in if asked. Join only if you expected the invitation.
2. Enter your name as colleagues should see it, and select **Join company**.

A list at the top of the sidebar now shows **Personal** and your companies. Choose one to switch. The page
clears when you switch, so nothing from one workspace shows in another.

A link works once, for 24 hours. If it no longer works, ask for a new one.

---

## 3. Manage people (owners and admins)

Select the company in the sidebar, then open **Company**.

- **Invite.** Under **Invitations**, choose Member or Admin and select **Create link**. Copy the link at
  once, because it is not shown again. Send it privately: whoever holds it can join. Neuron sends no email.
- **Change a role.** Under **People**, choose the new role and confirm.
- **Remove someone.** Select the remove button beside their name and confirm.

Role changes and removals count from the person's next request. If you are removed or get a lower role, your
open invitation links stop working.

The last owner cannot leave or take a lower role. Make someone else an owner first.

---

## 4. Share a knowledge base

Open the base, then **Sharing**. In a company you can share with:

- **Everyone in the company**, to read, or to read and edit. Its owners and admins can then manage the
  base too.
- **A role** that people's sign-in carries, such as `finance`. It reaches only people in this company, and
  only roles that the operator allows (`APP_KNOWLEDGE_SHARING_ROLES`).

| Access | Allows |
| :--- | :--- |
| Read | Search it, open its documents and cite them |
| Read and edit | Also upload and delete documents |
| Manage (roles only) | Also rename it and change who it is shared with |

> [!IMPORTANT]
> Once the service has its first company, sharing a **personal** knowledge base with a role gives nobody
> access. Create the base in the company and share it there.

---

## 5. Limits, export and leaving

**Limits.** Each company has its own limits beside each person's; whichever is reached first applies.
Owners and admins see the company's under **Usage**.

**Export.** Under **Settings**, an owner can download one JSON file with the list of people, the shared
knowledge bases and their document names. It holds no private data and not the files themselves. To export
or erase your own data, use **Your data** in each workspace: it covers only the one you are in.

**Leaving, or being removed.** Access ends at the next request.

| What you leave | What happens to it |
| :--- | :--- |
| Private chats, memories and unshared knowledge bases | Kept 30 days in case you return, then deleted |
| Knowledge bases you shared | Pass to an owner |
| Documents you added to a colleague's base | Stay with the company |

To return, you need a link made after you left.

---

## 6. Delete a company (owners)

Under **Settings**, type the company's name and select **Delete this company**. It closes at once for
everyone. After 30 days its chats, memories, knowledge bases and files are deleted. Until then, only the
operator can bring it back. Personal workspaces stay as they are. The audit log stays, and backups hold
the company's data until they expire.

---

## 7. Set it up (operators)

1. Read "Creating a company workspace" in [`OPERATIONS.md`](../../../OPERATIONS.md#creating-a-company-workspace)
   first. **Once a company exists you cannot go back to v1.4.0 or older, or rotate `APP_IDENTITY_HASH_KEY`.**
2. Set `APP_WORKSPACES_ENABLED=true`. It needs `APP_CHECKPOINTER=postgres`, `APP_AUTH_MODE=jwt`,
   `APP_CHECKPOINTER_SETUP_ON_STARTUP=false` and the least-privilege database role.
3. Give people the permissions `workspaces:read` and `workspaces:manage`, for example in
   `APP_AUTH_ROLE_PERMISSIONS`. Members need both: `workspaces:manage` is also what lets them join and
   leave. The permission alone gives no power in a company; the company role must allow the action too.
4. Create the company and its first owner:

   ```bash
   python -m neuron_agent.persistence.cli workspace create \
     --name "Acme" --owner-subject "<the owner's sub claim>" --owner-name "Asha"
   ```

5. Run `make prune-threads` on a schedule and keep `neuron-worker` running. Without them, the data of
   people who left and of deleted companies is not removed.
6. Only if companies may connect their own database (section 9): give the job in step 5 a key of its own, or the deletion of a
   company that tried to connect one never finishes and `prune` fails each time (`workspace_deletion_failed`).

   ```bash
   openssl ecparam -name prime256v1 -genkey -noout | openssl pkcs8 -topk8 -nocrypt -out deletion.pem
   openssl ec -in deletion.pem -pubout -out deletion.pub.pem
   ```

   The job gets the private key in `APP_DATA_GATEWAY_DELETION_KEY`, with `APP_DATA_GATEWAY_URL`,
   `APP_DATA_GATEWAY_SERVICE_TOKEN` and `APP_IDENTITY_ASSERTION_ISSUER`. The gateway gets the public key in
   `APP_DATA_GATEWAY_DELETION_PUBLIC_KEY`. Do not give the API this key, and leave
   `APP_WORKSPACE_DATA_SOURCES_ENABLED` and `APP_IDENTITY_ASSERTION_KEY` out of the job. Run `deploy/data_gateway/audit.sql` again first.

The limits are `APP_WORKSPACE_TOKEN_BUDGET`, `APP_WORKSPACE_MAX_CONCURRENT_RUNS`,
`APP_WORKSPACE_MAX_BYTES` and `APP_WORKSPACE_MAX_DOCUMENTS`
([configuration](../reference/configuration.md)). They are the same for every company.

### Try it on the local Docker stack

```bash
APP_WORKSPACES_ENABLED=true docker compose up --build -d
```

Find Alice's ID in the Keycloak console (<http://localhost:8180>, realm `neuron`, **Users**, `alice`), then:

```bash
APP_WORKSPACES_ENABLED=true docker compose run --rm setup \
  python -m neuron_agent.persistence.cli workspace create \
  --name "Acme" --owner-subject "<Alice's ID>" --owner-name "Alice"
```

Sign in as `alice` at <http://localhost:5173>. To let `bob` join, first give him the realm role
`neuron-user` in Keycloak: his own role, `neuron-reader`, may not join companies.

---

## 8. Use it from the API (developers)

Send the company's ID with each request. Without the header, a request works in the personal workspace.

```bash
curl http://127.0.0.1:8000/v1/me/workspaces -H "Authorization: Bearer $TOKEN"

curl http://127.0.0.1:8000/v1/knowledge/bases \
  -H "Authorization: Bearer $TOKEN" -H "X-Workspace-Id: $WORKSPACE_ID"
```

The server checks membership on every request. An unknown company, one you are not in and a closed one all
answer `404 workspace_not_found`. All routes are in the
[REST API reference](../reference/rest-api.md#9-company-workspaces).

---

## 9. Connect the company's database

This is being built (ADR 0024) and is off unless the operator turns on `APP_WORKSPACE_DATA_SOURCES_ENABLED`. An owner or admin whose sign-in has the `data:connect` permission opens **Company**, then **Data**:

1. Make a read-only login with the script on the page. Neuron refuses a login that can change data.
2. Select **Connect a database** and fill in the form. Neuron tests the login and saves it only if the test passes. The password is stored encrypted and is never shown again.
3. Tick the tables to use, and choose for each column: hidden, only counted, or shown. Text starts hidden. If the operator allows it, you can also agree to share **value lists** with the AI provider, and then choose one for a shown text column. It helps Neuron find what people mean in columns such as product or state, because the AI provider then gets every value of that column with each question. Don't choose it for names of people or other personal data. A column with more than 1,000 different values, or a value longer than 200 characters, is not listed, and a new value can take 5 minutes to appear.
4. Select **Save and turn on**. Until then nobody can ask. A database left unfinished for 24 hours is deleted.
5. Select **Definitions** to say what your words mean, such as "Leaver: anyone whose last working day is in the period, whatever the reason". Neuron uses them when it answers from this database. Everyone in the company can read them, and the AI provider gets all of them with each question, so don't write personal data in them. Definitions of who or what to count work best. Check a rate, such as an attrition rate, before you rely on it: those can still come out wrong.

Everyone in the company sees the same data. Whoever runs the database can see what people ask it, so a question waits for the person's approval once their chat has read anything else, such as notes or documents. What people wrote earlier in the same chat can be part of a question without asking them, as a follow-up question needs it, and the app tells them so. From then on, links in that chat's answers are shown as text, not to click. If a column's type changes in the database, the column is hidden until someone chooses again.

- **When the person who typed the password leaves** or becomes a member, the page reminds owners and admins to change it in the database and then under **Connection**. Neuron cannot change it for you.
- **Export** lists the databases with their settings, never the password. The owner then needs `data:connect` too.
- **Deleting the company** stops all questions at once. The connection and its password are deleted with everything else after the 30 days; until then, an operator can bring the company back with its database still connected. Remove the login from your database to end access yourself.

---

## 10. What does not work in a company yet

- MCP tools and LangGraph Agent Server. The operator's own data sources too: a company can only ask a database of its own, which is being built (ADR 0024, off by default).
- Creating a company in the web app: an operator does it.
- Joining through the company's own login (SSO) and billing. See the
  [backlog](../../product/NEURON_WORKSPACES_BACKLOG.md).

Companies are kept apart inside one database. A customer who needs a database or encryption key of their own
needs a separate deployment.
