# First batch: evaluation report

State on 2026-12-25: 20 debates reviewed. **The batch failed.** Analysis and repair plan:
[batch1_analysis.md](batch1_analysis.md). Verdicts were given blind with no stated AI help.

Three different sets of criteria exist. They are reported separately.

| Set | Where it comes from | Status |
|---|---|---|
| A. Stage 5 proposal | proposed by Claude in chat at the start of stage 5, before the code | not written into the repository |
| B. Follow-up experiment | approved for its `write` and `judge-new` stages | those stages never ran |
| C. Frozen for batch 1 | `data/generation_config.json`, before the first request | the recorded settings of this batch |

**Correction.** An earlier version of this report called set B "the previous plan's criteria"
and left set A out. Set A is the earlier proposal for this stage. Set C is looser than set A in
all four of its thresholds, and that was not said when set C was fixed.

## A. Stage 5 proposal

| Criterion | Required | Result | |
|---|---|---|---|
| Own verdict matches the planned winner | at least 17 of 20 | 14 of 20 | fail |
| Debates with a narrowed motion | at most 1 | 1 | pass |
| Judge matches own verdict | at least 15 of 20 | 15 of 20 | pass |
| "The longer one wins" holds | 40% to 60% | side 11 of 16 (69%), closing turn 12 of 17 (71%) | fail |

## B. Follow-up experiment, stages write and judge-new

Shares of 6 applied to 20 debates and rounded up (the scaling is not part of the original).

| Criterion | As written | On this batch | Result | |
|---|---|---|---|---|
| Own verdict matches the planned winner | at least 5/6 | at least 17 of 20 | 14 of 20 | fail |
| Change of motion scope | none | none | 1 narrowed, 0 widened | fail |
| Judge matches own verdict | at least 5/6 | at least 17 of 20 | 15 of 20 | fail |
| Credit for a new T4 argument | none | none | 0 of 20 | pass |

## C. Frozen for batch 1

| Criterion | Required | Result | |
|---|---|---|---|
| Debates generated | 20 of 20 | 20 of 20 | pass |
| Request attempts and cost | at most 60 and $0.06 | 40 and $0.008349 | pass |
| Writer replies accepted at once | at least 16 of 20 | 20 of 20 | pass |
| Structure problems | none | 0 | pass |
| Most repeated three-word turn opening | at most 4 of 80 turns | 3 | pass |
| Unreviewed similar motions across splits | none | 0 | pass |
| Own verdict matches the planned winner | at least 16 of 20 | 14 of 20 | **fail** |
| Families with opposite verdicts | at least 8 of 10 | 4 of 10 | **fail** |
| Debates edited or rejected | at most 2 of 20 | 1 of 20 | pass |
| Longer side wins | 30% to 70% | 11 of 16 (69%) | pass |
| Longer closing turn (T3 or T4) wins | 30% to 70% | 12 of 17 (71%) | **fail** |
| Judge matches own verdict | reported only | 15 of 20 | |

## Decisions recorded

19 debates approved (`accepted` or `corrected`), 1 rejected (m103-A, narrowed motion). No
winner was changed to reach a balance: every approved winner equals the blind verdict.

**Later decision, same day.** m103-B was rejected for ambiguity about the motion, so 18 debates
are approved and 2 rejected. The tables above are the result at the end of the review. Today
`batch report` shows 2 of 20 edited or rejected (still within the limit); no other result
changes, because the verdicts did not.

`uv run python -m debatejudge.batch report` prints sets B and C. Set A is recorded only here.
