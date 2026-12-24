# Authoring log: Acme's Ossie model (DG-01.08, #685)

| | |
| --- | --- |
| Model | [`acme.ossie.yaml`](acme.ossie.yaml), `acme_complaints`, spec `0.3.0.dev0` (Apache Ossie `main` at `91689e6`, as DG-00.02 pinned) |
| Written | 2026-12-05, by Claude in one session; certification `"Claude, DG-01.08; owner to confirm"` |
| Inputs | `deploy/acme/sql/01_schema.sql`, the CFPB field reference, and the loaded slice (54,376 complaints). No evaluation questions exist yet; none were read |
| Contents | 8 datasets, 10 relationships, 3 dataset metrics, 2 model metrics; 18 certified terms |
| Left out | `complaints.zip_code` (personal data) and `responses.company_public_response` (free text), as tagged in `sources.json` |

## Claims checked against the loaded slice

| Claim in the model | Check | Result |
| --- | --- | --- |
| Complaints received in 2025 | `min`/`max(date_received)` | 2025-01-01 to 2025-12-31 |
| `submitted_via` is Web, Phone, Referral or Postal mail; almost all Web | counts | Web 54,032; Phone 152; Referral 119; Postal mail 73 |
| `tags` is Older American, Servicemember, both, or empty for most | counts | empty 53,007; Servicemember 974; Older American 310; both 85 |
| Five company responses | counts | Closed with explanation 31,705; non-monetary relief 22,306; monetary relief 266; Untimely response 95; In progress 4 |
| "Timely" differs from the response "Untimely response" | `timely_response = false` vs response | 227 not timely vs 95 "Untimely response" |
| 11 product categories | `acme.products` | 11 rows |
| A complaint with no state is in region OTHER | `state_code IS NULL` | 97 rows, all OTHER |

## Certification

Terms are certified one by one: a field can be certified without its dataset. Acme's list
certifies every dataset it draws fields from, so the question does not arise here.

## Stored values (DG-02.16)

The neuron extension's `stored_values` lists every value of a short certified category field,
so the gateway's engine can match a name written differently ("money transfer, virtual currency
or money service") to the one stored value. Each list is shown to every caller's engine prompt, so
list only values the owner is content for every role's engine to see. Where the values belong to
those of another listed term, group them: `issues.issue: {by: products.product_name, values:
{"Credit card": [...]}}` tells the engine which product has which issue names. The loader accepts only
certified text fields on `category` columns, at most 100 short plain-text values each, with no
repeats. `tests/integration/test_postgres_acme.py` checks that each list is exactly the values
the data holds.

## Values that mean "not known" (DG-02.24)

`unknown_values`, in the same extension, lists what a field stores when the value is not known,
where the data uses something other than NULL: `superhero.weight_kg: [0]`, `full_name: ["-"]`.
The baseline engine is told to read each as NULL in that column. The loader accepts certified text or
number fields, with values of the field's type. Every role's engine prompt shows them. It does not
change `query_metric`: a certified metric's own SQL must leave them out. Acme lists none.

## Validation

- The gateway's loader (`src/neuron_agent/data_gateway/semantic.py`) validates the model
  against the vendored pinned schema. It also checks unique names, keys and relationships,
  that every dataset reads a table in Acme's registry entry, and that every certified term
  exists. `tests/unit/test_data_gateway_semantic.py` runs this, and it passes.
- Apache Ossie's own validator, `validation/validate.py` with `python/src/ossie/_loading.py`
  and `core-spec/ossie-schema.json` at the pin (91689e6), was run on 2026-12-06 and passed:
  `Validation PASSED: acme.ossie.yaml`. Its schema is byte-identical to the vendored copy.
  The files were read before running (no subprocess, network or `eval`). As a negative
  control, a copy whose `states_to_regions` and `complaints_to_regions` relationships name
  an undeclared field fails with two `[Reference]` errors.
- Acme's data owner confirmed the certified terms on 2026-12-06.

## Keeping the context in step

A pull request that changes `deploy/acme/sql/` must also change this model or
`acme.verified.json`, or say why not with a line `Context unchanged: <reason>` in its description.
CI's `context-drift` job checks this (DG-04.01).
