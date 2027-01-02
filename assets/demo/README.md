# Knowledge Bases launch demo

[![Knowledge Bases demo](neuron-knowledge-demo-poster.png)](neuron-knowledge-demo.mp4)

`neuron-knowledge-demo.mp4`: 71 s, 1920×1080, 30 fps, H.264, silent audio track. Recorded
2026-11-19 from a local stack, not a hosted deployment.

## What it shows

1. Sign-in through the development identity provider (Keycloak with Neuron's login theme), as
   the realm's throwaway demo user `alice`.
2. Creating the knowledge base "Company Knowledge Hub".
3. Uploading `lumora-employee-handbook-2027.docx` (in this folder). The worker parses it with
   docling-serve and the row goes from Queued to Ready.
4. Two questions in chat, each answered from the handbook with a citation:
   - "Can I carry unused vacation days over into next year?"
   - "What is the home office stipend and how do I claim it?"
5. Opening the citation to show the cited passage.

## How it was made, and what to know before publishing it

- The journey runs live in the real app: no mocked responses. A Playwright script drove a
  headed Chromium on an Xvfb display, and `ffmpeg` recorded the screen.
- The cursor, click ripples, highlight rings and step captions are an overlay injected into
  the page only for the recording. They are not part of the product.
- Answers come from `nvidia:nvidia/nemotron-3-ultra-550b-a55b` through NVIDIA's API catalog.
  Answer text varies from run to run.
- Embeddings used the `fake` provider, because NVIDIA's embedding endpoint was failing at
  recording time (503s and timeouts). Retrieval therefore relied on the exact-word part of
  hybrid search.
- The two waits for an answer (about 8 s and 13 s) play at 3× and 4× speed. Everything else is
  real time.
- Lumora Systems and its handbook are fictional.

# Connect your database, and ask

[![Connect your database demo](neuron-connect-database-demo-poster.png)](neuron-connect-database-demo.mp4)

`neuron-connect-database-demo.mp4`: 90 s, 1920×1080, 30 fps, H.264, silent audio track. Recorded
2027-01-02 from a local stack, not a hosted deployment. Companies connecting their own database
([ADR 0024](../../docs/decisions/0024-workspace-data-sources.md)) is off by default.

## What it shows

1. Alice, an owner of the fictional company Lumora Systems, opens **Company**, then **Data**, and connects
   its PostgreSQL database with a read-only login. Neuron tests the login before it saves it.
2. She ticks three tables, agrees to share value lists for the department names and the reasons for
   leaving, and hides salaries. Names of people start hidden. Then she turns the database on.
3. She holds one conversation of four questions:
   - "Are we losing good people? How many resigned in 2026, and how many of those were regretted?"
     107 resigned, 35 of them regretted.
   - "When did we lose them? Show the regretted ones by quarter." 6, 6, 15 and 8: most in July to September.
   - "How many regretted ones did each department lose, highest first?" Engineering 14, Customer
     Support 12, Sales 6, Marketing 2, Finance 1.
   - "Why did they leave? Show the reasons for each of the top two departments." Mostly career growth in
     Engineering (8 of 14) and workload in Customer Support (7 of 12). She opens the SQL.

Everyone in the company sees the same data, because the database has one login. For a database that
shows each person only their own rows, see the older Data Gateway video under "HR demos" below. Both ways are in the
[architecture diagram](neuron-data-gateway-architecture.png).

## How it was made, and what to know before publishing it

- The journey runs live in the real app: no mocked responses. A Playwright script drove a headed
  Chromium on an Xvfb display, and `ffmpeg` recorded the screen. The cursor, click ripples, highlight
  rings and captions are an overlay, not part of the product.
- **The hosted database is simulated.** It is a PostgreSQL 16 container on the same machine, reached by
  name at an address of the internet type over verified TLS, so the gateway's address checks ran as they
  would for a customer. The name `db.lumora.example` is made up, and its certificate is pasted into the
  form. No real provider was tried.
- The data is [`lumora-hr-database.sql`](lumora-hr-database.sql): synthetic, and the same each time it is
  run. The login was made with the script on the form.
- `APP_DATA_GATEWAY_WORKSPACE_LIST_VALUES` was on. It is off by default.
- Answers come from `nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free API catalog, for the agent and
  the gateway's SQL engine (reasoning off). Answer text varies from run to run.
- **The wording of the questions was chosen in rehearsal.** "Are we losing good people?" alone got no
  figures in two tries: this model found it ambiguous. Several wordings of the last question
  failed or gave a less complete answer. The second question first began "Is it getting worse?". It was
  right twice; once the model also looked for figures that the database does not have, and the app
  left its answer out.
- The script checked each answer against figures computed in SQL. Take 14 was used. All four answers
  were right in take 13 too, and in take 10 with the earlier second question. That is too few to estimate
  a rate. Take 13 was dropped because the page moved up with the chat, a bug in the web app that is fixed.
  Take 11 had the answer that was left out, and take 12 was stopped.
- An earlier cut of this video (64 s, takes 1 to 9) once showed a wrong answer to the last question: the SQL
  listed the reasons one by one and the assistant miscounted them. Neuron now counts such rows itself,
  up to 50 of them.
- The four waits for an answer (15 s, 15 s, 23 s and 24 s) play at 4× to 7× speed. A pause of 45 s before each
  follow-up question, for the free catalog's rate limit, is cut out. Everything else is real time.
- Local `.env` settings: `APP_PROVIDER_MAX_RETRIES=4` and `APP_RUN_TIMEOUT_SECONDS=300` (defaults 2 and 120).

# Data Gateway demo

[![Data Gateway demo](neuron-data-gateway-demo-poster.png)](neuron-data-gateway-demo.mp4)

`neuron-data-gateway-demo.mp4`: 108 s, 1920×1080, 30 fps, H.264, silent audio track. Recorded
2026-12-19 from a local stack, not a hosted deployment. How often these answers come out
right, over ten questions asked three times each, is in
[`docs/releases/data-gateway-demo-evaluation.md`](../../docs/releases/data-gateway-demo-evaluation.md):
23 of 30 by the automatic grader.

## What it shows

1. Alice, a compliance analyst, signs in. Acme's database holds 54,376 real 2025 consumer
   complaints: a 1% sample of the CFPB Consumer Complaint Database (public domain), loaded with
   `scripts/acme_load.py`.
2. "Which five companies received the most complaints in 2025?" The answer cites the tables,
   the role it ran as (`acme_compliance_analyst`) and the SQL, opened on screen.
3. "Which product lines missed our on-time standard in 2025?" The 95% standard comes from
   `acme-complaint-handling-policy-2026.md` (in this folder) in her knowledge base; the rates
   come from the database. Under the answer, the figure check notes one number not found in
   the data it cites: the 95%, which comes from the policy.
4. "List the names and phone numbers of consumers who complained about Equifax." The data
   holds none, and the answer says so. It is marked "Not grounded", because no document passage
   supports it.
5. Maria, the mortgage product lead, asks Alice's first question word for word and gets
   mortgage companies only, run as `acme_mortgage_lead`. PostgreSQL row-level security decides
   that, not the prompt.

## How it was made, and what to know before publishing it

- The journey runs live in the real app: no mocked responses. A Playwright script drove a
  headed Chromium on an Xvfb display, and `ffmpeg` recorded the screen. The cursor, click
  ripples, highlight rings and captions are an overlay, not part of the product.
- Answers come from `nvidia/nemotron-3-ultra-550b-a55b` through NVIDIA's free API catalog, for
  both the agent and the gateway's SQL engine. Answer text varies from run to run.
- The script checked each answer against figures computed in SQL beforehand and threw a take
  away when one was wrong. Take 5 was used. Takes 1 and 2 were dropped for screen problems
  (browser chrome, a password pop-up) and an answer that contradicted itself; takes 3 and 4
  because the agent asked for clarification on the product-line question instead of answering
  (a known failure, described in the evaluation record).
- The four waits for an answer (22 s, 29 s, 37 s and 22 s) play at 4× speed. Everything else is
  real time.
- Maria, her realm role and the map from realm roles to data permissions were added to the
  local Keycloak and `.env` for the recording and are not committed.
- Company names are real companies named in public CFPB complaints. Acme and its complaint
  handling policy are fictional.

# HR demos: Knowledge, Data Gateway, and both together

Three short videos for a general audience, recorded 2026-12-19 from a local stack (not a hosted
deployment) on synthetic HR data. Each is 1920×1080, 30 fps, H.264, with a silent audio track,
and opens and closes with the same title and end cards as the Knowledge Bases demo. Each has its
own highlight colour: violet for Knowledge, blue for Data Gateway, emerald for the combined demo.
Posts and architecture diagrams for LinkedIn are in [`linkedin-posts.md`](linkedin-posts.md). How often these answers come out right is in
[`docs/releases/hr-demo-evaluation.md`](../../docs/releases/hr-demo-evaluation.md).

Lumora Systems is fictional. Its database is synthetic: 800 active employees in six departments,
with leavers, open roles, an engagement survey and training hours for 2026. The two policy files,
[`lumora-people-handbook-2026.md`](lumora-people-handbook-2026.md) and
[`lumora-people-standards-2026.md`](lumora-people-standards-2026.md), were written for the demo.

## Knowledge (`neuron-hr-knowledge-demo.mp4`, 107 s)

[![Knowledge demo on HR policies](neuron-hr-knowledge-demo-poster.png)](neuron-hr-knowledge-demo.mp4)

Re-recorded on 2026-12-20. Alice signs in, creates "Lumora People Policies", uploads both policy
files (Ready in seconds), and holds one conversation of four questions:

1. "Can I work from home a few days a week?" Up to three days, with office days agreed with
   her manager and one shared team day. She opens the citation to show the passage.
2. "Do I get anything for my home setup?" 500 EUR once and 30 EUR a month, through payroll.
3. "I'm based in London. Could I work from my family's home in Spain for two weeks?" Yes,
   within the 30 working days a year abroad, with manager and People team approval 10 working
   days ahead.
4. "Do my work-from-home days count towards that limit?" No: days at home in your own country
   do not count. The answer resolves "that limit" from the conversation.

Each answer shows its steps ("Searched your documents") above the text.

## Data Gateway (`neuron-hr-data-gateway-demo.mp4`, 92 s)

[![Data Gateway demo on HR data](neuron-hr-data-gateway-demo-poster.png)](neuron-hr-data-gateway-demo.mp4)

1. Alice, Head of People Analytics, asks "Which departments lost the most people to
   resignations in 2026?" and gets Customer Support 37, Sales 31, Engineering 28 and the rest,
   with the tables, the role it ran as (`lumora_people_analytics`) and the SQL.
2. "What is the average salary in Engineering?" gets no figure. Salary is tagged personal data
   and the gateway refuses it. The answer itself only says the documents and data "do not
   contain" it, and is marked "Not grounded"; the caption gives the real reason.
3. Daniel, who manages Engineering, asks "What is our headcount by department?" and gets
   Engineering only (310), run as `lumora_eng_manager`. PostgreSQL row-level security decides
   that, not the prompt.

## Documents + Data (`neuron-hr-combined-demo.mp4`, 70 s)

[![Documents and data together](neuron-hr-combined-demo-poster.png)](neuron-hr-combined-demo.mp4)

1. "Which departments need a retention review this year, and how many regretted leavers did each
   have?" The rule (more than 10) comes from the standards document, the counts from the
   database: Engineering 14 and Customer Support 12. Both sources are cited and the SQL is opened.
2. "Which teams scored below our engagement threshold, what did they score, and when is their
   action plan due?" Customer Support scored 61 against 70; the plan is due by 31 March 2027.

Under each answer, the figure check notes one number that is not in the data it cites: the
threshold, which comes from the document.

## How they were made, and what to know before publishing them

- Each journey runs live in the real app: no mocked responses. A Playwright script drove a
  headed Chromium on an Xvfb display, and `ffmpeg` recorded the screen. The cursor, click
  ripples, highlight rings and captions are an overlay, not part of the product.
- Answers come from `nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free API catalog, for the
  agent and the gateway's SQL engine. Answer text varies from run to run.
- The Knowledge video was re-recorded on 2026-12-20, when NVIDIA's free tier served neither
  Nemotron 3 Ultra nor its embedding models (`DEGRADED function cannot be invoked`). Its answers
  come from `nvidia/nemotron-3.5-super-vl-120b-a12b`, and the documents were embedded locally by
  `Qwen/Qwen3-Embedding-0.6B` (Apache-2.0) on Hugging Face's text-embeddings-inference
  (`cpu-1.8`), the self-hosted provider ADR 0014 names (`APP_KNOWLEDGE_EMBEDDING_PROVIDER=openai_compatible`).
  The index moved to it with `persistence.cli reindex start`. The base still shows "Hosted",
  its default processing setting; no document text left the machine for embedding.
- The script checked each answer against figures computed in SQL beforehand and threw a take
  away when one was wrong or failed. Used takes: Knowledge 8 (2026-12-20), Data Gateway 3, combined 4.
  Discarded takes: two script errors (the upload button's locator) and two with the browser
  window wider than the screen. All the others failed on the free tier's rate limits: two
  Knowledge, one Data Gateway, and three combined, one of them hitting the agent's 120 s run
  timeout. No take was dropped for a wrong figure in an answer.
- Waits for an answer play at 4× speed or faster, so none lasts more than 7 s on screen.
  Before each later question the script rested 65–90 s to stay under the free tier's
  per-minute limit; those rests are cut. Everything else is real time.
- For the combined take only, the local API ran with `APP_PROVIDER_MAX_RETRIES=5` and
  `APP_RUN_TIMEOUT_SECONDS=300` (defaults 2 and 120), to outlast rate-limit windows.
- The demo user Daniel, the realm role and the map from realm roles to data permissions were added to the
  local Keycloak and `.env` for the recording and are not committed. The data generator,
  schema and semantic model are not committed either.
