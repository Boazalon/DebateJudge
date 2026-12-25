# DebateJudge: design

Status: **approved on 2026-12-24 with corrections**, merged below. Documentation checked on 2026-12-24. Implementation stages are in [plan.md](plan.md).

## 1. Goal

A small specialist model that judges a short English debate and returns the winner, the decisive clash and evidence-based reasoning. A Python CLI runs either the original model or the model with the trained LoRA adapter.

Non-goals: checking claims against the outside world, judging delivery or style, ties, other speaker or turn counts.

## 2. Approved decisions

| Topic | Decision |
|---|---|
| Debate | English, two participants, four turns |
| Output | `winner` (A or B), `decisive_clash`, `reasoning` |
| Judging criteria | argument quality, rebuttal, comparative weighing |
| Evaluation | winner accuracy, decisive clash correctness, grounded reasoning |
| Data | 100 train, 20 validation, 30 test, all new (initial target, 2026-12-25; before that 150 train) |
| Train structure | 50 motion families (5 per category, none from the pilot), two debates each, opposite winners |
| Teacher / student | Gemma 4 31B / Qwen3.5-2B |
| Teacher access | free variant for the pilot; paid usage needs separate approval |
| Training | LoRA with Unsloth on free Google Colab |

## 3. Feasibility findings

**Student** ([model card](https://huggingface.co/Qwen/Qwen3.5-2B))
- `Qwen/Qwen3.5-2B`, revision `15852e8c16360a2fea060d615a32b45270f8a8fc`, Apache 2.0, not gated, 4.55 GB.
- This is the instruction-tuned checkpoint. "Original model" means this checkpoint without the adapter, not the separate `-Base` repository.
- It is multimodal (`Qwen3_5ForConditionalGeneration`). We use text only.
- Non-thinking by default. The card warns that the 2B model is prone to thinking loops.

**Unsloth** ([fine-tuning guide](https://unsloth.ai/docs/models/qwen3.5/fine-tune))
- About 5 GB VRAM for 2B LoRA. The official 2B notebook records a T4 run in 16-bit: 5.1 GB peak, 30 steps (vision data, Unsloth 2026.2.1).
- For text, freeze the vision layers (`FastLanguageModel.get_peft_model` does so by default).
- 4-bit QLoRA is not recommended for Qwen3.5. Use 16-bit LoRA.
- 18 of the 24 layers use linear attention and have no `q/k/v/o_proj`. The MLP targets (`gate/up/down_proj`) are what puts LoRA in every layer: 96 modules in total.
- Unsloth can replace a model ID by its own mirror and then drops the revision. `use_exact_model_name=True` prevents this.

**Precision on a T4, which has no bf16** (read in the source of Unsloth 2026.12.16 and unsloth_zoo 2026.12.13, confirmed by the [T4 run](t4_check_results.md) of 2026-12-25)
- `qwen3_5` is on Unsloth's `FORCE_FLOAT32` list, because its linear-attention layers give NaN in fp16. Without bf16, the frozen weights stay 16-bit, the training computes in float32 and the loss scaler starts at 256.
- fp16 mixed precision is therefore not used, and `UNSLOTH_FP16_INIT_SCALE` has no effect on this model. `UNSLOTH_GATED_NORM_FP16` is on by default in this release. We set neither.
- The kernels for linear attention are bundled with unsloth_zoo.
- A dtype mismatch with 2B on a T4 was marked fixed ([issue 4970](https://github.com/unslothai/unsloth/issues/4970)), but a later comment reports it again in 2026.7.6, inside the vision tower. Text input does not reach that code, and it did not occur in our run.

**Colab environment** ([package list of 2026-12-24](https://github.com/googlecolab/backend-info))
- Python 3.13, torch 2.14.1, transformers 5.24.1, datasets 5.0.1. The last two are too new for Unsloth 2026.12.16, so `requirements-colab.txt` pins older ones.
- The pins were installed and ran together on a T4.

**Teacher** ([free endpoint](https://openrouter.ai/api/v1/models/google/gemma-4-31b-it:free/endpoints), [paid endpoints](https://openrouter.ai/api/v1/models/google/gemma-4-31b-it/endpoints), [limits](https://openrouter.ai/docs/api-reference/limits))
- `google/gemma-4-31b-it:free`: served by Google AI Studio only. 20 requests per minute, 50 per day below 10 purchased credits, 1000 per day from 10. Accepts `response_format`, `seed` and `reasoning`, but does not list structured outputs.
- `google/gemma-4-31b-it` (paid): $0.097 to $0.75 per million input tokens, $0.10 to $1.15 per million output tokens. Quantization differs between providers.
- Gemma 4 is Apache 2.0 ([model card](https://huggingface.co/google/gemma-4-31B-it)). No restriction on training another model with its outputs was found. The Gemma Terms of Use page was not read.

**Colab** ([FAQ](https://research.google.com/colaboratory/faq.html)): GPU type and availability are not guaranteed, runtimes last at most 12 hours and time out when idle.

**Not verified:** assignment deadline.

## 4. Input

```json
{
  "motion": "High schools should start no earlier than 9:00 a.m.",
  "turns": [
    {"speaker": "A", "text": "..."},
    {"speaker": "B", "text": "..."},
    {"speaker": "A", "text": "..."},
    {"speaker": "B", "text": "..."}
  ]
}
```

- Exactly four turns in the order A, B, A, B. Turn number is the position (T1 to T4).
- A supports the motion, B opposes it.
- Motion: 5 to 25 words. Each turn: 50 to 110 words. English.
- Extra keys are rejected, both at the top level and in a turn, so that a label cannot reach the model by accident.
- "English" is checked only as "contains Latin letters".
- The CLI rejects input that breaks these rules and says which rule failed.

## 5. Output

```json
{
  "decisive_clash": "Whether a later start actually increases how long students sleep.",
  "reasoning": "A says later starts add sleep [T1]. B argues students would just go to bed later [T2]. A only repeats the claim and never answers that mechanism [T3], so B's doubt stands and outweighs the promised benefit [T4].",
  "winner": "B"
}
```

| Field | Rule |
|---|---|
| `decisive_clash` | One sentence, at most 25 words, starts with "Whether", neutral, does not say who won |
| `reasoning` | 2 to 4 sentences, at most 90 words, cites turns as `[T1]` to `[T4]` including at least one turn from each speaker, no facts absent from the debate |
| `winner` | `"A"` or `"B"` |

Exactly these three keys, in this order, JSON only. The key order puts the analysis before the verdict.

Approved parsing rules:
- An output that breaks a rule (length, citations, key set or order, text around the JSON) keeps its extracted judgement and is marked not strictly valid. Only an output with no single unambiguous answer has no value.
- Citations such as `[T1]` do not count toward the 90-word limit.
- Grouped citations (`[T1, T3]`) are a format error: the output is not strictly valid. Content rules read them as `[T1] [T3]`. The raw reply is kept; a training target stores the expanded form. Ranges (`[T1-T3]`) are not expanded.

## 6. Judging standard

Used in the teacher prompt, the judge prompt and human review.

1. **Argument quality:** a claim with a reason and support, relevant and consistent. Not eloquence, length, outside knowledge or the judge's own opinion.
2. **Rebuttal:** answers the opponent's actual argument. An unanswered argument stands.
3. **Comparative weighing:** explains why one impact matters more (size, likelihood, reversibility, who is affected, time frame).

Procedure: find the disputed question the result turns on, decide who won it on argument quality and rebuttal, apply the weighing, name the winner.

Last-word rule: B speaks last. T4 may answer anything said in T1 or T3, including with a new reason against that claim. A new independent argument in T4 gets no credit, because A cannot answer it: a new harm or benefit that answers nothing A said and was not already in T2. To test a point in T4, remove the A claim it replies to. If it still stands as a separate reason to reject the motion, it is a new argument, even when it is phrased as a reply.

A bare assertion is not an argument: it earns nothing even when unanswered. Both speakers are judged on the motion exactly as worded; adding exceptions or a softer policy does not defend it.

## 7. Evaluation

| Metric | Method | A point is given when |
|---|---|---|
| Winner accuracy | automatic | prediction equals the gold winner |
| Decisive clash | human, 0/1 | both speakers argued about it, it is more specific than the motion, and it is the gold question (paraphrase allowed) **or an alternative equally well supported by the debate** |
| Grounded reasoning | automatic pre-check, then human, 0/1 | citations exist and cover both speakers, every attribution matches the cited turn, nothing is invented, and the reasons support the predicted winner |

**Alternative clashes**
- "Equally well supported" means the reviewer can point to turns showing that both sides contested it and that the result turns on it at least as much as on the gold question.
- Alternatives seen while reviewing validation and test data are recorded in `alternative_clashes` before any model runs.
- An alternative accepted later, during blind scoring, is recorded with a one-line reason. Because scoring is blind, both models get the same rule.

**Scoring and reporting**
- **Format validity** is reported separately. Content is scored after removing code fences and surrounding text, the same way for both models. Unparseable output scores 0 on all three.
- **Overall task score:** mean of the three metrics over the test set. Also report how many examples pass all three.
- **Blind review:** the two models' outputs are shuffled and unlabelled while the human scores them.
- Report counts (such as 21/30), per-example improved / regressed / same, accuracy split by gold A and gold B, number of A and B predictions, and clash points that came from alternatives.
- **Limit of n=30:** with no regressions, about six examples have to improve before the difference is distinguishable from chance (exact McNemar test, p < 0.05).

## 8. Data generation

### Approaches considered

| Approach | Trade-off |
|---|---|
| One call writes the debate and labels it | Cheapest. The label is not independent of the writing, and balance is uncontrolled |
| Write debates freely, then judge | Independent label, but winners and weakness types come out unbalanced |
| **Blueprint, then blind judge (chosen)** | About twice the calls. Balanced by construction and the label is checked independently |

### Protocol

1. **Motion bank.** The teacher proposes about 160 motions across 10 categories. A human removes duplicates and assigns a `family_id` and a split to each family, before any debate exists.
2. **Pilot.** 6 train families, 2 debates each, on the free teacher. Used to check the prompts and for the training feasibility run (section 10) before any further generation.
3. **Blueprint**, drawn by our code: intended winner, how the loser falls short (drops a point, weak reason, no weighing, rebuts the wrong thing, overclaims), and margin (clear or close).
4. **Write.** The teacher receives the motion and blueprint and returns four turns. Both sides get real strengths, side lengths differ by at most 15%, and no giveaway phrases.
5. **Blind judge.** A separate call sees only the standard and the debate, and returns the output of section 5.
6. **Automatic checks:** schema, word limits, citations, duplicates. A response that fails is retried at most twice.
7. **Disagreement.** When the judge's winner differs from the blueprint, the example is **not** discarded automatically, in any split. The human reads the debate and decides from its content: keep the intended winner and rewrite the reasoning, take the judge's answer, fix the debate, or reject it.
8. **Human review of every expected output** in every split: winner, decisive clash, and the reasoning claim by claim against the cited turns. For validation and test the reviewer chooses the winner before seeing the label. Each example ends as `accepted`, `corrected` or `rejected`, the last two with a note. A verdict and a judgement belong to one version of a debate: after its turns are edited the example is `pending` until a new verdict and a new judgement. Verdicts and decisions are kept as append-only history, with any AI assistance. A verdict also records whether a speaker narrowed or widened the motion, and a decision whether the judge credited a new T4 argument.
9. **Balance.** Each train family keeps one debate won by each side. A winner is never changed to reach the balance: if review leaves both with the same winner, one debate is fixed and judged and reviewed again, or regenerated. Validation and test quotas are filled in generation order, so no example is dropped for being hard.
10. **Shortcut checks** after review: across all 150, "more words wins" and "longer T4 wins" must each predict the winner 40% to 60% of the time.
11. **Freeze** the test file and record its SHA-256 before training.

**Composition**

| Split | Motion families | Debates per family | Winner A / B |
|---|---|---|---|
| Train | 50 | 2, one won by each side | 50 / 50 |
| Validation | 20 | 1 | 10 / 10 |
| Test | 30 | 1 | 15 / 15 |

The paired train debates stop the model from tying a topic to a winner. The other 25 train families of the bank are held back as replacements. Validation and test winners are decided by the owner alone, without AI help; the review tool refuses anything else.

### Teacher access

- **Pilot:** `google/gemma-4-31b-it:free`, through the course key, at no cost. No schema enforcement, so our validator checks every response.
- **Full dataset:** about 300 requests before retries. At 50 per day that takes about a week. The paid endpoint (estimated under $1) needs **separate approval**, and the client refuses a paid model unless that approval is switched on in its configuration. If paid: one pinned provider with structured outputs and `seed`, no fallbacks.
- **Stage 2 exception (approved 2026-12-24):** motion generation uses the paid `google/gemma-4-31b-it` on the pinned endpoint `primeintellect/fp8`, at most $0.10 and 16 request attempts including retries. The worst-case cost is reserved before each request. Later stages need their own approval.
- **Stage 3 exception (approved 2026-12-24):** the pilot uses the same paid endpoint, at most $0.10 and 32 request attempts including retries, instead of the free pilot above.
- Reasoning is set explicitly: off for writing, on for judging.
- Record the key balance and limits before and after each generation session.

**Saved per example:** ids, category, split, blueprint, expected output, `alternative_clashes`, model id, provider, parameters, prompt version, request ids, time, review status and note.

## 9. Split isolation

- **Category** is a broad area such as transport or education. It appears in all splits on purpose.
- **Scenario family** is one policy action on one object or group, with every variant of it: rewording, reversed polarity, other winner, regeneration. A family lives in exactly one split. Pilot families stay in train permanently. A family with several motions in the bank gets one debate motion, the first one; the others are not used. Splits are stable: later runs keep existing assignments and only fill open places. A motion with a `hold` reason stays in reserve.

Test: could the winning arguments of one debate be reused directly in the other? If yes, or if unsure, they are one family.

| Motion compared with "Cities should ban private cars from historic centers" | Verdict |
|---|---|
| "Historic centers should stay open to private cars" | same family (reversed) |
| "Cities should charge drivers to enter the center" | same family (the same arguments transfer) |
| "Public transport should be free" | different family, same category |

Enforcement: family ids do not intersect between splits; a text-similarity scan across splits (motions and turns) flags pairs for human review; a human reads the full motion list. Any few-shot example in a prompt comes from train. The prompt is developed on validation only.

## 10. Training and inference

Order: feasibility run on pilot examples, full dataset, prompt development on the original model using validation, prompt freeze, full training with that prompt, one run of both models on test.

### Loss on the answer only

- Prompt tokens are labelled `-100`, so they do not contribute to the loss.
- The tokens that keep a label decode to the expected JSON and the end-of-turn token, nothing else from the input.
- The masked prefix is identical to the prompt used at inference (same chat template, thinking disabled).
- No example is truncated.
- Checked on the batch the trainer actually receives, not only on the formatted text.

### Proof that training worked

A falling loss is not proof on its own. All of these must hold, both in the feasibility run and in full training.

| Check | Passes when |
|---|---|
| Finite loss | every logged step is finite |
| Optimizer updates | applied and skipped steps are counted (a skip is read from the loss scaler); LoRA `B` matrices, which start at zero, are non-zero afterwards |
| Adapter integrity | expected files exist, base ID and revision are recorded, every tensor is finite, SHA-256 is recorded |
| Reload | a fresh process loads it with no missing or unexpected adapter keys; logits on a fixed probe match the trained model in memory (largest difference at most 0.1) and differ from the model with the adapter disabled (at least 1.0) |

If the feasibility run fails, first find the cause in its report. If it cannot be fixed within this setup, the options are Transformers with PEFT (allowed by the assignment) or a smaller model. Both change an approved decision and need approval.

### Inference

- Save the adapter and logs to Drive during training.
- Evaluation: greedy decoding, `max_new_tokens=320`, same prompt, precision, hardware and session for both models.
- CLI: prints base model, mode and adapter; prints output and elapsed time per input; explains load and inference errors; uses a logging library and never logs secrets.

## 11. Risks

| Risk | Mitigation |
|---|---|
| fp16 training on T4 fails for 2B | Early feasibility run in Unsloth's float32 mode, then ask |
| No free GPU when needed | Start early, checkpoint to Drive |
| Free teacher limit too slow for 200 debates | Decide on paid usage after the pilot |
| Reviewing 150 expected outputs takes many hours | Review in batches as data is generated |
| Teacher writes and judges, so its biases repeat | Blind human labelling of validation and test, full review |
| 30 test examples give wide uncertainty | Report counts and paired changes, claim no more than they show |
| All data is synthetic from one teacher | State that results measure new motions from the same generator, not human debates |
| Speaking order favours B | Last-word rule, balanced winners, accuracy reported per gold side |
