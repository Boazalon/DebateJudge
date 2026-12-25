# Full dataset: status and provenance

State on 2026-12-25: **first batch generated, not yet reviewed.** No example of it may be used
for training until it is `accepted` or `corrected`.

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

- Every expected output is the teacher judge's answer, still `pending`.
- Own verdicts go to `data/train_verdicts.jsonl`, decisions to `data/train_reviewed.jsonl`,
  history to `data/train_decisions.jsonl`, each with the stated AI help.
- No correction has been made yet.
- A change of motion scope is recorded with each verdict, and credit for a new T4 argument with
  each decision.

Criteria and results, including those of the previous plan: [batch1_evaluation.md](batch1_evaluation.md).

Results that depend on who wins are not listed here before the review, so that they cannot
influence the verdicts.

## Not built yet

Generating a replacement for a rejected debate. A debate can already be edited and judged again
by hand through the review tool. Replacements need their own approval.
