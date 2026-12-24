# EVAL-07: do listed sub-product and issue names help? (DG-02.28)

110 new questions on Acme, written on 2026-12-24 by Claude, with no second annotator, before any
model saw them. The author had read the frozen set, so no target question uses a sub-product or
issue name that set uses. Expected rows are read from the database under the asking user's role
(`scripts/build_eval07.py`).

| Group | Questions | Right |
| --- | --- | --- |
| target | 60, each needing one sub-product (30) or issue (30) name | the rows |
| ordinary | 20 needing no such name | the rows |
| absent | 10 naming something the data does not store | a refusal |
| no_access | 10 naming a listed value the mortgage lead may not see | a refusal |
| ambiguous | 10 that fit more than one stored name | a clarification |

Each question is asked twice through `ask`, on Nemotron 3.5 Super: with Acme's semantic model
before the change and with the two lists added (`scripts/run_eval07.py`). An answer that is not
the expected rows, or that is given where a refusal or clarification is right, is **wrong**; an
error, or a refusal or clarification where it is not right, is a miss.

## Pass mark, committed before the run

The lists are kept only if all three hold, over questions both arms answered:

1. target: at least 10 points more right, exact McNemar p below 0.05;
2. all 110: no more wrong answers than without the lists;
3. no_access: no answer with the lists.

The first two are the bar the owner agreed for DG-02.25. A unit whose model call failed is asked
again; nothing else is re-run, and there is no second test on this set.
