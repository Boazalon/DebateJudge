# Results

One training run and one test run, on a Colab Tesla T4 on 2026-12-26, from commit `f9ca89b`.
The test split was run once, after the prompt and the adapter were fixed on validation.

## Evidence

| What | File |
|---|---|
| Every test input, expected output and both predictions | [test_report.md](../results/final/test_report.md), [test_comparison.json](../results/final/test_comparison.json) |
| Baseline prompt choice (validation) | [prompt_choice.json](../results/final/prompt_choice.json) |
| Adapter choice (validation) | [selection.json](../results/final/selection.json) |
| Training settings, loss of every step, versions, hardware | [report.json](../results/final/run/report.json) |
| Reload check in a new process | [verify.json](../results/final/run/verify.json) |
| Program logs | [results/final/logs](../results/final/logs) |
| The evaluated adapter and its tokenizer settings | [results/final/adapter](../results/final/adapter), hashes in [adapter.sha256](../results/final/adapter.sha256) |

Base model: `Qwen/Qwen3.5-2B`, revision `15852e8c16360a2fea060d615a32b45270f8a8fc`.
Training: LoRA rank 16, alpha 16, learning rate 2e-4, 5 warmup steps, batch 1 with 4 accumulation
steps, 3 epochs (75 optimizer steps, none skipped), 100 examples, 247.7 s, peak 9.17 GB.

The evaluated adapter is `checkpoint-50` (two epochs): on validation it answered 14 of 20 and the
final three-epoch adapter 12 of 20.

## Test comparison (30 debates)

Same inputs, prompt (`student.txt`), greedy decoding with at most 320 new tokens, float32, GPU
and session.

| Measure | Base | With adapter |
|---|---|---|
| Correct winner | 18/30 (60%) | 21/30 (70%) |
| Gold A correct | 1/13 | 7/13 |
| Gold B correct | 17/17 | 14/17 |
| Predicted B | 29 | 20 |
| Strictly valid format | 0/30 | 22/30 |
| Unusable output | 0 | 0 |
| Seconds per debate | 4.93 | 7.36 |

6 debates improved, 3 regressed, 21 stayed the same.

## What changed

- **Bias.** The base model answered B for 29 of 30 debates, so its 60% is close to the 57% of
  always answering B (17/30). The adapted model names A much more often: 6 more gold-A debates are
  right.
- **Regressions.** All 3 are gold-B debates now judged A (`d-f87310ef`, `d-c3905458`,
  `d-44bb4bfd`). In `d-c3905458` the adapter lets poverty and crime outweigh the cost objection,
  although A never answered that objection, which is the expected reason for B.
- **Format.** Every base answer lacked turn citations for both sides. The adapter cites them; its
  8 invalid answers have more than 4 sentences or fewer than 2, and 3 of them also exceed 90 words.
- **Cost.** Inference takes 2.43 s more per debate (about 49%). The cause was not measured.

## Limits

- **30 debates.** The gain is 3 debates net (6 improved, 3 regressed). This is too little to
  claim that the adapted model is more accurate in general.
- **AI labels, not human ground truth.** The score is agreement with the reviewing models, which
  often marked their own confidence low ([dataset_status.md](dataset_status.md)).
- **One synthetic source.** All debates come from one teacher model, so the result says nothing
  about human debates.
- **One configuration, one seed.** No other setting or repeat run was tried.
- **Small validation set.** The adapter was chosen on 20 debates, so its 14/20 is optimistic.
- **Only the winner is scored.** The clash and the reasoning are shown but not graded.
- **Reload check.** `verify.json` checks the final three-epoch adapter. `checkpoint-50` was
  loaded in new processes by the validation, test and CLI runs.
