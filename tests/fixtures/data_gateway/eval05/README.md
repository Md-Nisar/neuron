# EVAL-05: BIRD training questions, without the hints that give a stored value away

400 questions on databases no earlier set used, for DG-02.27: does telling the engine's model how
each column is written, without any value, make it answer more questions correctly?

- **Source:** `birdsql/bird23-train-filtered` (BIRD's own cleaned training questions) and the
  databases of BIRD's `train.zip` (SHA-256
  `66e9e3115b59559554013aa3b124156249f30437a6b4e4f96de3d2dfb5ae8cbc`), both CC BY-SA 4.0.
- **Built by:** `scripts/build_eval05.py`, whose docstring gives the rules for databases,
  questions, formats and sampling. `cases.json` has SHA-256
  `187f31c65dcfeca54519a7ec2543617d345dd0ee0ee3af3356f22aab2a18dc0a`.
- **Two parts:** 150 `ordinary` questions, at random from every usable one; and 250 `target`
  ones, whose gold query compares a value with a column that has a format.
- **Hints:** BIRD gives a hint with each question. Values it writes that the question does not,
  and clauses that show how a value is cut or matched, are taken out. Both arms see the same text.
- **Formats:** the output of `scripts/suggest_formats.py`, unedited. Its rules were corrected
  while the set was built, before any question was put to a model.
- **Used once,** on 2026-12-22 (`docs/releases/eval-05/dg-02.27-record.md`): it must not be used
  to tune the gateway and then measure it.

## Pass mark, set before any run

Each question goes through `ask` twice, without and with the formats, on the same model.

1. On the 250 `target` questions, at least 10 percentage points more correct answers with formats,
   with an exact McNemar p below 0.05.
2. On all 400, no more wrong answers with formats than without.

If either is missed, the feature's code is removed and only the record is kept.

## Limits

- The `target` questions were chosen because formats could help them: a gain there is not the gain
  on everyday questions. The `ordinary` part is reported apart for that.
- The gold answers were not all checked by hand, and some are wrong.
- The questions are public, so a model may have been trained on them.
