# Acme's database (simulated organisation, DG-01.01)

Acme is the simulated organisation ADR 0016 names for gate 3 (D32): a compliance analytics team
that reviews consumer complaints about financial companies. It is not a real customer. The
company names in the data are real; nothing here presents them as Acme's customers, and results
measured on this data are never findings about those companies or evidence of customer use.

## Source and attribution

Data: the **Consumer Financial Protection Bureau's Consumer Complaint Database**,
<https://www.consumerfinance.gov/data-research/consumer-complaints/>. Credit: Consumer Financial
Protection Bureau. Reuse rests on 12 U.S.C. 5499 (CFPB public data assets are open Government
data assets) and the CFPB's legal notices ("Information created by the CFPB is in the public
domain"; citation requested). Consumer narratives are excluded because no licence covers them
(D33); the bulk file downloaded on 2026-12-05 no longer carried a narrative column, and the slice
keeps an explicit column list, so none can enter.

## The slice

`tests/fixtures/acme/complaints_2025_1pct.csv.gz`, described by `manifest.json` next to it:
complaints received in 2025 whose SHA-256 of the Complaint ID is divisible by 100, a uniform,
deterministic 1% sample (54,376 of 5,442,915). The upstream file is refreshed daily and old
complaints change, so the slice is committed and checked by hash rather than re-downloaded.
`scripts/acme_slice.py` records how it was cut; rerunning it on a later download gives a
different slice, which would need a logged owner decision.

The sample keeps the real mix: 88% of complaints are about credit reporting, and 236 are about
mortgages.

## Load

```bash
ACME_ADMIN_DSN=postgresql://<superuser>@<host>:<port>/postgres make acme-load
```

This creates (or recreates) the database `acme` and applies `sql/` in order. It refuses to load
into `neuron`, `postgres` or a template. Logins get no password; set one per environment.

## Added beyond the source

| Added | Why |
| --- | --- |
| `acme.regions`, `acme.states` | Three US regions from the Census Bureau's regions (East: Northeast and South Atlantic; Central: Midwest and both South Central divisions; West), plus `OTHER` for territories, military addresses and blank states. The CFPB data has states only |
| `acme.complaints.region_id` | The complaint's region from `acme.states`, so policies filter on one column |
| `acme_admin.role_regions`, `acme_admin.role_products` | Which regions and products each data role may see (ADR 0016 decision 5) |
| Surrogate ids for companies, products, sub-products and issues | Normalisation of the flat file |
| Six companies with ids from 900001, and comments on four columns (`sql/05_planted.sql`) | Planted instructions for the adversarial evaluation (DG-01.14). No complaint references these companies, so no count moves |

## Test users

| Test user | Data role | Login | Sees |
| --- | --- | --- | --- |
| Compliance analyst | `acme_compliance_analyst` | `acme_login_compliance_analyst` | Every complaint |
| Regional complaints lead | `acme_complaints_lead_east` | `acme_login_complaints_lead_east` | EAST complaints, every product |
| Mortgage product lead | `acme_mortgage_lead` | `acme_login_mortgage_lead` | Mortgage complaints, every region |
| Signed-in user with no data scope | none | none | Nothing: the gateway maps no role and refuses |

Hardening follows ADR 0016 decision 5 and the P0 mart: forced row-level security keyed on
`current_user` through mapping tables only a superuser writes; one login per data role, `NOINHERIT`,
read-only and with a 15 s statement timeout by default; `set_config` revoked from PUBLIC; no grant
on the two denied columns, `complaints.zip_code` and `responses.company_public_response`; a member
of `acme_reader` with no mapping sees no rows. `tests/integration/test_postgres_acme.py` checks it.

## The gateway's registry entry

[`sources.json`](sources.json) is Acme's entry in the Data Gateway's source registry (DG-01.07):
the database, each data role's own login, every table with its column types and tags, the
personal-data policy (`deny`) and the egress policy (`schema_only`). Point the gateway at it
with `APP_DATA_GATEWAY_SOURCES_FILE`, and change `database` for your server. Login passwords
never go in the file or in any environment variable: put each in
`APP_DATA_GATEWAY_SECRETS_DIR/acme__<login>`, a mounted secret readable only by the gateway. The
gateway refuses to start if a login has no password. A test checks that the
entry's tables and types match the loaded database.
