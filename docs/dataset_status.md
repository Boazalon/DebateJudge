# Full dataset: status and provenance

State on 2026-12-26: **the final splits are exported** (see below). History: the first batch was
reviewed on 2026-12-25, and **it failed its criteria**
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

## Completion (approved 2026-12-26)

Plan and budget: [plan.md](plan.md). Settings frozen before the first request in
`data/generation_config_completion.json`: the same model and provider, the original
`writer.txt` and `judge.txt`, at most $0.40 and 400 attempts.

| Part | File | Debates |
|---|---|---|
| train | `data/train_b3.jsonl` | 60 |
| validation | `data/validation_b3.jsonl` | 20 plus 4 spare |
| test | `data/test_b3.jsonl` | 30 plus 6 spare |
| train reserve | `data/train_b4.jsonl` | 10, generated only if train falls short of 100 |

Split isolation:

- The 12 pilot debates count as train. Their families are in no other split (checked by
  `completion check`, which also compares turns across all files).
- The spare held-out families come from the bank's reserve, and from two train families that
  never had a debate (`m095`, `m017`).
- Three reserve families were left out before generation: `m024` (the arguments of `m058` in
  train transfer to it), `m007` and `m059` (word overlap with a validation motion).
- Planned winners of validation and test are shuffled, so the review order does not reveal them.
- Found after generation: `m017` (autonomous weapons, test) and `m091` (autonomous transport,
  train) share words. `m017` is excluded from the review and the splits, so 35 test debates
  remain. It was not in the last similarity scan before generation.

## Generation result (2026-12-26)

| Item | Value |
|---|---|
| Debates | 120 of 120, none failed |
| Attempts | 248 of 400 |
| Cost | $0.060155 of $0.40 |
| Automatically rejected replies, retried | 4 writer or judge replies, 4 empty answers |
| Structure and split isolation checks | no problems |

## Final splits (2026-12-26)

| Split | Debates | Winner A / B | SHA-256 |
|---|---|---|---|
| train | 100 | 40 / 60 | `8ab35e8cab1bbdb08bfa6a815be0b020138af84cdabbfdf2f5e527fc7e2b59ac` |
| validation | 20 | 8 / 12 | `b6e59603f3bb5e417c27e83531ce5b45a2e6f81af4cbbd530c01e63d1a1328e8` |
| test | 30 | 13 / 17 | `cf72ced0f06aa11e7f3b1ea2fd49cb940e665a98b7573a82c1aeaf5299e1872b` |

Files in `data/splits/`, written by `final_review export`. **The test split is frozen** at the hash
above; check with `cd data/splits && shasum -a 256 -c SHA256SUMS`. Verified independently of the
export (`results/logs/splits_verification.log`): sizes, strict output format, all approved, no
family or turn shared between splits, no duplicate id, all 10 categories in every split, no
unreviewed similar motions, no test text in a prompt.

## Where the labels come from

| Split | Source of the decision | Debates |
|---|---|---|
| train | owner, no AI help (batch 1) | 18 |
| train | owner approved, with AI drafting or assistance (pilot) | 12 |
| train | AI only: Claude Sonnet 5.6 | 70 |
| validation | AI only: blind winner by Claude Opus 5.6; labels checked by Opus 8, Sonnet 12 | 20 |
| test | AI only: blind winner by Claude Opus 5.6; labels checked by Opus 9, Sonnet 21 | 30 |

The teacher (`google/gemma-4-31b-it`) wrote the debates and first labels. No person reviewed the
120 AI decisions before the import; the owner approved the import. Every exported AI-reviewed
example says so in its `note`, and its history names each model.

**Limits of these labels**

- Validation and test are **not human ground truth**. The final comparison measures agreement
  with the reviewing model, and both reviewers are Claude models.
- The reviewers marked their own confidence `low` on 45 of 70 train, 14 of 20 validation and 18
  of 30 test debates. Many of these debates are close.
- Winners lean to B. Always answering B scores 17/30 on test, so report accuracy per gold side.
- An Opus safety classifier stopped 6 of 7 review subagents; the remaining 120 debates went to a
  Sonnet session, with the Opus results unchanged.

Reviewer prompt: [ai_review_prompt.md](ai_review_prompt.md). Inputs and raw results:
`data/ai_review/`. Corrections to show: [correction_examples.md](correction_examples.md).

## Commands

    uv run python -m debatejudge.completion run      # paid; resumes where it stopped
    uv run python -m debatejudge.completion check    # counts, structure, split isolation
    uv run python -m debatejudge.final_review status
    uv run python -m debatejudge.final_review train --ai none      # or the AI help used
    uv run python -m debatejudge.final_review validation --ai none
    uv run python -m debatejudge.final_review test --ai none
    uv run python -m debatejudge.final_review export  # writes data/splits/

Evidence: the generation log is `results/logs/completion_generation.log`; every correction and
rejection, with the example before and after, is in `data/*_decisions.jsonl`.
