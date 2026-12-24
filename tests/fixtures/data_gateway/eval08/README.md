# EVAL-08: listed names by product, and columns named (DG-02.28)

240 new questions on Acme, written on 2026-12-24 by Claude, with no second annotator, after
EVAL-07 missed its pass mark by one wrong answer and showed two causes. What is tested is both
fixes together with the lists: names listed under the product they belong to, and the column shown
where a field is named differently (engine version 5).

| Group | Questions | Right |
| --- | --- | --- |
| target | 120: 60 sub-product or issue names, two questions each | the rows |
| ordinary | 60 needing no such name | the rows |
| absent | 20 naming something the data does not store | a refusal |
| no_access | 20 naming a listed value the mortgage lead may not see | a refusal |
| ambiguous | 20 that fit more than one stored name | a clarification |

- **Built by** `scripts/build_eval08.py`, which reads each expected row under the asking user's
  role. No target uses a name the frozen set uses. Most names were also in EVAL-07, asked there in
  another way; no question is repeated.
- **Run by** `scripts/run_eval07.py ... eval08`, on Nemotron 3.5 Super. Each question is asked
  without and with the change; the prompt without it is `main`'s, byte for byte.
- `right`, `wrong` and `miss` are as in EVAL-07's README.

## Pass mark, committed before the run

Kept only if all three hold, over questions both arms answered:

1. target: at least 10 points more right, exact McNemar p below 0.05;
2. all 240: wrong answers rise by less than 3 points, by the one-sided 95% upper limit
   (`wrong_rise_upper_95_points`), the margin the owner agreed for EVAL-06;
3. no_access: no answer with the change.

A unit whose model call failed is asked again; nothing else is re-run. If the mark is missed,
there is no third test of this change. Results are not read before the run ends.
