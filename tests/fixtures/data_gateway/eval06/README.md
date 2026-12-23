# EVAL-06: DG-02.27 tested again, on questions EVAL-05 did not ask

800 questions for one retest of column formats, which met EVAL-05's first pass mark and missed its
second (`docs/releases/eval-05/dg-02.27-record.md`). The feature is that of commit `43c3974`,
unchanged.

- **Built by:** `scripts/build_eval06.py`, whose docstring gives the rules. `cases.json` has
  SHA-256 `e4eaa7cdf105c61a495e7d50342c6864e3e129b848f407e1d1c3585677508965`.
- **Source, hints, databases, semantic models and formats:** EVAL-05's
  (`tests/fixtures/data_gateway/eval05/`), CC BY-SA 4.0.
- **Questions:** none that EVAL-05 asked, by wording or by gold query. 600 `ordinary` ones at
  random from the 2,976 left; then 200 `target` ones, whose gold query compares a value with a
  column that has a format, at most 20 a database.
- **Run by:** `scripts/run_eval05.py DIR OUT.jsonl --set eval06`.
- **Used once,** on 2026-12-22 and 23 (`docs/releases/eval-06/dg-02.27-retest-record.md`): it must
  not be used to tune the gateway and then measure it.

## Pass mark, set before any run

Each question goes through `ask` twice, without and with the formats, on
`nvidia/nemotron-3-ultra-550b-a55b`.

**Changed on 2026-12-22, with the owner's agreement, before any result was read:** the mark first
named EVAL-05's model, `nvidia/nemotron-3.5-super-vl-120b-a12b`. It was refusing most calls, and
Ultra is the model of the demos and the nightly evaluation. The 64 replies it had given (of 1,600)
were set aside with the two arms not compared, and the run began again from none. If Ultra misses
the mark there is no return to the first model.

1. On the 200 `target` questions, at least 10 percentage points more correct answers with formats,
   with an exact McNemar p below 0.05.
2. On all 800, wrong answers rise by less than 3 percentage points: the one-sided 95% upper limit
   of the rise (`wrong_rise_upper_95_points`) is below 3.

If both are met, the feature is adopted, off unless a data owner writes formats. If either is
missed, it is dropped for good: there is no third test. Results are not read before the run ends.

## What the second mark can show

If formats truly add no wrong answers, 800 questions meet it about 85% of the time; if they add 1
point, about 58%; if they add 3, about 6% (simulated, at EVAL-05's rate of
change, which another model may not share). EVAL-05's own
answers would have missed it: a rise of 1.0 points, upper limit 3.5.

## Limits

- The databases are EVAL-05's, so this tests new questions, not new databases. The model is
  another, so it is not an exact repeat of EVAL-05.
- EVAL-05's other limits hold: `target` questions were chosen because formats could help them, the
  gold answers were not all checked by hand, and the questions are public.
