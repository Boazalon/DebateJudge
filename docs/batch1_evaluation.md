# First batch: evaluation report

State on 2026-12-25: 20 debates generated, **no verdict recorded yet**. Results that need a
review are marked pending.

The batch is the first test of the corrected writer prompt. The previous plan meant to test it
in the `write` and `judge-new` stages of the follow-up experiment, which never ran because the
experiment stopped earlier ([experiment1_results.md](experiment1_results.md)).

## Previous plan's criteria

Set for those two stages. Shares of 6 are applied to 20 debates and rounded up.

| Criterion | As written | On this batch | Recorded in | Result |
|---|---|---|---|---|
| Own verdict matches the planned winner | at least 5/6 | at least 17 of 20 | `blind` | pending |
| No change of motion scope | none | 0 narrowed, 0 widened | `blind` | pending |
| Teacher judge matches own verdict | at least 5/6 | at least 17 of 20 | `blind` | pending |
| No credit for a new T4 argument | none | 0 of 20 | `walk` | pending |

## Criteria fixed for this batch

Frozen in `data/generation_config.json` before the first request.

| Criterion | Required | Result |
|---|---|---|
| Debates generated | 20 of 20 | 20 of 20 |
| Request attempts and cost | at most 60 and $0.06 | 40 and $0.008349 |
| Writer replies accepted at once | at least 16 of 20 | 20 of 20 |
| Structure problems | none | 0 |
| Most repeated three-word turn opening | at most 4 of 80 turns | 3 |
| Unreviewed similar motions across splits | none | 0 |
| Own verdict matches the planned winner | at least 16 of 20 | pending |
| Families with opposite verdicts | at least 8 of 10 | pending |
| Debates edited or rejected | at most 2 of 20 | pending |
| Longer side wins | 30% to 70% | pending |
| Longer closing turn (T3 or T4) wins | 30% to 70% | pending |
| Teacher judge matches own verdict | reported only | pending |

## Where the two differ

| Subject | Previous plan | This batch |
|---|---|---|
| Verdict against the plan | at least 5/6 (17 of 20) | at least 16 of 20, looser |
| Judge against the verdict | at least 5/6, required | reported only |
| Motion scope | no change allowed | not listed |
| New T4 argument | no credit allowed | not listed |

Both sets are reported. Neither replaces the other, and the owner decides what the results
allow. The recording of motion scope and T4 credit was added after the batch was generated and
before any verdict; the frozen settings are unchanged.

## Reading the results

`uv run python -m debatejudge.batch report` prints both sets once all 20 verdicts exist. A
scope or T4 answer that was not recorded counts as a failed criterion, never as zero cases.
Verdicts carry the stated AI help; agreement with AI-assisted verdicts is not agreement with
independent human judgement.
