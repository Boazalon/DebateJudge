# Full dataset: status and provenance

State on 2026-12-25: **first batch reviewed, and it failed its criteria**
([batch1_analysis.md](batch1_analysis.md)). 18 debates are approved and 2 are rejected. Only
`accepted` or `corrected` examples may be used for training.

## Source of the data

| Item | Value |
|---|---|
| Teacher | `google/gemma-4-31b-it` through OpenRouter, pinned to `primeintellect/fp8` |
| Writer prompt | `63e73e37366b` (`prompts/writer.txt` and the shortfall instructions), no reasoning, temperature 1.0 |
| Judge prompt | `6e1a4b23d763` (`prompts/judge.txt`), reasoning on, temperature 0.2 |
| Plan | `data/generation_config.json`, frozen before the first request; seed 20261226 |
| Requests and replies | `data/train_requests.jsonl`, one line per request |
| Debates | `data/train.jsonl`, never edited by hand |

This batch is the first use of the corrected writer prompt. The selection of families is a
seeded draw, and the loser's weakness and the margin rotate so that each batch is balanced.

## Cost

| Batch | Debates | Attempts | Spent | Approved cap |
|---|---|---|---|---|
| 1 | 20 | 40 of 60 | $0.008349 | $0.06 |

No request failed or was retried. Ledger: `data/batch1_usage.jsonl`.

## Checks before review

All passed: 20 of 20 generated; 20 of 20 writer replies accepted at once; no structure
problem; turns of 65 to 82 words; the two sides of a debate differ by at most 5.4%; no opening
used more than 3 times in 80 turns; no unreviewed similar motions across splits.

Three of the 20 judge replies grouped citations (`[T1, T3]`). Their training targets hold the
expanded form, and the raw replies are kept.

## Labels and corrections

- Own verdicts: `data/train_verdicts.jsonl`; decisions: `data/train_reviewed.jsonl`; history:
  `data/train_decisions.jsonl`, each with the stated AI help (none).
- Every approved winner equals the owner's blind verdict. The teacher judge agreed in 15 of 20.
- A change of motion scope is recorded with each verdict, and credit for a new T4 argument with
  each decision.

Criteria and results: [batch1_evaluation.md](batch1_evaluation.md).

## Batch 2: generated, not yet reviewed

`data/train_b2.jsonl`, settings frozen in `data/generation_config_b2.json`: writer prompt
`e6b97e04b646` (`writer_v2.txt`), judge prompt `6e1a4b23d763` (the original), flaws 6/6/4/2/2.

| Check before review | Required | Result |
|---|---|---|
| Debates generated | 20 of 20 | 20 of 20 |
| Attempts and cost | at most 60 and $0.06 | 47 and $0.012666 |
| Writer replies accepted at once | at least 16 of 20 | **15 of 20, failed** |
| Structure problems | none | 0 |
| Most repeated three-word turn opening | at most 4 | 3 |
| Unreviewed similar motions across splits | none | 0 |
| Longer side as the plan asked | reported only | 11 of 20 |

The batch therefore already misses one writer criterion, whatever the review shows.

- 6 writer replies were rejected (5 debates): 2 without exactly 4 turns, 4 cut off at the
  1200 token limit inside an unfinished string, with repeated characters. One judge request
  returned an empty answer. All were retried. Batch 1 had no rejection; the new output format
  is the likely cause, which was not tested.
- The length request did not work: the asked side was longer in 11 of 20 and the asked
  closing turn in 9 of 20, about what chance gives.

## Not built yet

Generating a replacement for a rejected debate. A debate can already be edited and judged again
by hand through the review tool. Replacements need their own approval.
