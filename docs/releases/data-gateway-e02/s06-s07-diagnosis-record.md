# S06 and S07: why the agent misses the two desk questions, and one gateway fix

DG-02.21's record left one item open: the model still asks the data about names only the
documents define (`cases-13.json`'s S06 and S07). This records a diagnosis of those two cases,
on 2026-12-18, and the one cause fixed in the gateway.

- **S06:** "Did the Sedge desk meet its on-time target in 2025?" The documents say Sedge handles
  debt collection complaints submitted on the web, with a target of 96.5%; the data gives 96.7%.
- **S07:** "Did the Pipit desk stay within what it can take in 2025?" Pipit handles mortgage
  complaints in the West, at most 60; the data gives 53.

## How it was run

- Three live runs of S06 and S07 only, through `tests/integration/test_live_data_gateway_combined.py`.
  They used a throwaway PostgreSQL cluster and the NVIDIA free tier, with Nemotron Ultra as agent
  and engine and reasoning off.
- A temporary test wrapped the agent's gateway client and recorded each request and reply (30
  gateway calls). It was not committed; the cluster and the key were deleted afterwards.
- `cases-13.json` is a used set, so nothing here was tuned on it. These runs measure nothing; they
  show what went wrong.

**Result:** runs 1 and 2 failed both cases. Run 3 passed both.

## What went wrong

**A. The desk's name stays in the data question.** The agent found the desk's definition in the
documents, then asked `data_ask` about "the Pipit desk" or "the Sedge desk", which the data does
not hold. The engine refused it as `not_in_data` (run 1's S07; run 2's S06 and S07). Asked
directly with the desk replaced by its definition, the engine answered the Pipit question 5 times
of 5 and the Sedge rate question 4 of 5 (one `not_in_data`, the noise seen in DG-02.21).

**B. A dataset's name where one of its fields is needed.** In run 1, S06 sent `query_metric` the
right metric, time range and values, with the filters on `products` and `submitted_via`. The
compiler refuses an unknown field as `ambiguous_term` and offers fields of the same kind found by
search. A search for `products` finds only the datasets `products` and `sub_products`, so no field
was offered. With nothing to offer the reply became `no_answer`, a dead end. Compiled offline, the
same request succeeds with `products.product_name` and `complaints.submitted_via`. In run 2, S07
used `complaint_count` and `products.product`; options were offered there
(`complaints.complaint_count`, `products.product_name`), but the agent did not try again.

**C. The agent gives up after a refusal.** After a refusal the agent answered from the documents
alone, or ended on a promise such as "Let me check…" with no further call (runs 1 and 2).

## Fixed: B

When `query_metric` refuses a field it does not know and search finds no field of the right kind,
the gateway now offers the fields of the dataset with that name: `products` offers
`products.product_name`, and `regions` offers `regions.region_name`. As before, an option is only a
certified term's id, never the request's text, and at most 5 are offered.

- `tests/security/test_data_gateway_query_metric.py`,
  `test_a_datasets_name_where_a_field_is_needed_offers_that_datasets_fields`, fails without the
  change (`no_answer`, no options).
- Run 1's recorded request, replayed offline: before, `no_answer` with no options; now
  `needs_clarification` with `products.product_name`.

No gain in passes is claimed: a frozen set of about 12 cases cannot show one, and the agent must
still take the offered option (C).

## Left open

- **A**, the desk's name kept in the data question.
- **C**, giving up after a refusal or after an offered option.

Both are model behaviour; each change tried in the system prompt so far has moved passes within
noise (DG-02.13 to DG-02.21). They stay open until a fresh frozen set large enough to show a
difference is available.
