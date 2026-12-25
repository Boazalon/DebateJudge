# DebateJudge: implementation plan

Status: **approved on 2026-12-24**; stages 1 and 2 implemented and reviewed; the motion bank was approved on 2026-12-24 ([motion_review.md](motion_review.md)). Stage 3 is complete: all 12 pilot examples are reviewed ([pilot_review_status.md](pilot_review_status.md)). Stage 4 is complete: the T4 run of 2026-12-25 met every criterion ([t4_check_results.md](t4_check_results.md)). Stage 5 was approved on 2026-12-25 up to its first batch of 20 debates, which was reviewed and **failed its criteria** ([batch1_analysis.md](batch1_analysis.md); of the repair plan there, the code, both new prompts and the judge development test are done; the new judge showed no gain, and batch 2 is not approved). The rest of stage 5 and later stages are not approved. The follow-up experiment stopped on 2026-12-25 at its T4 criterion ([experiment1_results.md](experiment1_results.md)). Spec: [design.md](design.md). Read both.

**Goal:** a Python CLI that judges short debates with `Qwen/Qwen3.5-2B`, with and without a trained LoRA adapter, plus an honest comparison of the two.

**Architecture:** one package under `src/debatejudge/`. Data generation and tests run on the Mac and need no GPU. Training and model inference run on Colab, which clones the public repository. One prompt builder serves training, evaluation and the CLI.

**Stack:** Python 3.12 with `uv`, standard `logging`, `pytest`, `httpx` for OpenRouter; Unsloth and transformers v5 on Colab.

## Global rules

- Boaz Alon is the sole Git author. No AI co-author lines.
- Small commits, one independent functional unit each, with the relevant tests run first. Conventional Commits in English, describing the technical change only.
- Commit and push only with approval. Existing history is not rewritten.
- One change at a time: write the test, see it fail, implement, see it pass.
- Unit tests use fake model and API responses. No network, no GPU.
- Keys live in `.env`, never in Git, logs or notebooks. You add the key to the file yourself.
- Log key stages, timings and errors with exception details; every line has a timestamp and level.
- No paid API call without separate approval.

## Stages

| # | Stage | Who acts | Needs before starting |
|---|---|---|---|
| 1 | Skeleton and schemas | Claude | plan approval, dependency install |
| 2 | Teacher client and motion bank | Claude, you review | free API calls, your key in `.env` |
| 3 | Generation, review tools, pilot | Claude, you review | stage 2 |
| 4 | **Training feasibility gate** | you run Colab | push approval |
| 5 | Full dataset | Claude, you review | stage 4 passed, **free or paid decision** |
| 6 | Inference, CLI, baseline | Claude, you run Colab | stage 5 |
| 7 | Full training | you run Colab | stage 6 prompt frozen |
| 8 | Test comparison | you score blind | stage 7 |
| 9 | Submission | both | stage 8 |

---

### Stage 1: skeleton and schemas

**Files:** `pyproject.toml`, `uv.lock`, `.gitignore`, `.env.example`, `src/debatejudge/{logging_setup,schema,prompt}.py`, `prompts/student.txt` (draft), `tests/test_schema.py`

**Interfaces**
- `validate_debate(data: dict) -> Debate`, raises `ValidationError` naming the broken rule
- `parse_judgement(text: str) -> ParsedJudgement` with `value: Judgement | None`, `strict_valid: bool`, `errors: list[str]`
- `build_messages(debate: Debate) -> list[dict]`, turns passed as JSON data

**Acceptance**
- `uv run pytest` passes on Python 3.12.
- `git check-ignore .env` prints `.env`; `.env.example` has an empty key.
- Rejected, each with its own test: three turns, order A, B, B, A, a 49-word turn, a turn with no Latin letters.
- Invalid output, each with its own test: extra key, winner `"C"`, no citation from B, citation `[T5]`, 91-word reasoning, cut-off JSON (no exception).
- Fenced JSON parses with `strict_valid == False`.
- A turn containing instructions or JSON stays inside its own field of the message.

### Stage 2: teacher client and motion bank

**Files:** `src/debatejudge/{teacher,motions}.py`, `data/motions.csv`, `tests/test_{teacher,motions}.py`

**Interfaces**
- `TeacherClient.complete(messages, *, reasoning: bool) -> Reply` (text, request id, model, provider, token counts)
- `assign_splits(families: list[Family], quotas: dict[str, int], seed: int) -> dict[str, str]`
- `find_leaks(rows) -> list[Leak]`

**Acceptance**
- A model id without `:free` raises unless `allow_paid=True` (default `False`).
- Stops cleanly at the daily limit; at most two retries; the key never appears in a log line.
- At least 125 reviewed families plus reserve; splits 75 / 20 / 30; every category in every split.
- No family id in two splits; you have read the similarity flags and the full motion list.

### Stage 3: generation, review tools, pilot

**Files:** `src/debatejudge/{generate,review,dataset}.py`, `prompts/{writer,judge}.txt`, `data/pilot.jsonl`, `tests/test_{generate,dataset}.py`

**Interfaces**
- `make_blueprint(family, intended_winner, seed) -> Blueprint`
- `generate_example(client, blueprint) -> Example` (`review_status="pending"`, `judge_agrees: bool`)
- `apply_review(example: Example, decision: ReviewDecision) -> Example`
- `load_split(path) -> list[Example]`, `check_split(examples) -> list[str]`

**Acceptance**
- A judge disagreement reaches the review queue and is never dropped (test).
- A run stopped by a rate limit resumes without duplicating or losing examples (test).
- Pilot: 12 debates from 6 train families, all passing automatic checks.
- You reviewed all 12 expected outputs, including reasoning; each family has opposite winners.
- Request count and balance recorded. The original "zero paid calls" rule was replaced by the stage 3 approval below.

**Approval (2026-12-24):** paid `google/gemma-4-31b-it` on `primeintellect/fp8`, at most $0.10 and 32 request attempts including retries, with its own ledger (`data/stage3_usage.jsonl`).

**Commands**
- `uv run python -m debatejudge.generate estimate` (no network) / `run [--limit N]` (paid, resumes from `data/pilot_requests.jsonl`)
- `uv run python -m debatejudge.review blind` (own verdict, everything else hidden), then `walk` (accept, correct or reject); also `list` / `show ID` / `check` / `sheet`

**Review files:** the generated `data/pilot.jsonl` is never edited. Own verdicts go to `data/pilot_verdicts.jsonl`, decisions to `data/pilot_reviewed.jsonl`.

**Correction after management review (2026-12-24):** new writer and judge prompts, grouped-citation handling and blind review. Not yet verified with the model; the full pilot is not regenerated before a small approved experiment.

*If the free endpoint refuses requests because of an account data-policy setting (not verified), changing it is your decision.*

### Stage 4: training feasibility gate

**Files**

| File | Role |
|---|---|
| `src/debatejudge/train_checks.py` | the checks, as pure functions without torch |
| `src/debatejudge/train.py` | encoding, training, saving, reload and the command line |
| `notebooks/train_colab.ipynb` | installs, runs both commands, downloads the reports |
| `requirements-colab.txt` | pinned Colab dependencies |
| `tests/test_{train_checks,train,notebook}.py` | offline tests with a fake tokenizer |

**Commands** (GPU; the notebook runs both)
- `python -m debatejudge.train run --out DIR` writes `adapter/`, `probe.pt` and `report.json`
- `python -m debatejudge.train verify --out DIR` runs in a new process and writes `verify.json`

Uses only the 12 pilot examples and the draft prompt: rank 16, alpha 16, learning rate 2e-4, batch 1 with 4 accumulation steps, 24 optimizer steps. The adapter is thrown away.

**Your part:** approve the push (Colab clones the public repository), choose a T4 runtime, Run all, and return the downloaded archive.

**Acceptance (all required; a falling loss alone does not pass)**
- GPU, library versions and base revision are logged.
- Labels: only the answer and end token are unmasked; the prefix equals the inference prompt; nothing truncated.
- Loss finite at every step.
- Skipped steps only among the first five; every LoRA `B` matrix is non-zero; all 24 layers have LoRA; nothing outside LoRA is trained, and nothing in the vision tower.
- Adapter files present, tensors finite, SHA-256 recorded.
- Fresh process: no missing or unexpected keys; probe logits match the trained model and differ with the adapter disabled.
- Peak VRAM and run time recorded.

**Fail:** stop. No full dataset until you choose a way forward.

### Stage 5: full dataset

**Files:** `src/debatejudge/batch.py`, `tests/test_batch.py`, `data/{train,val,test}.jsonl`, `data/generation_config.json`

**Initial target:** 100 train (50 families), 20 validation, 30 test, all new. The 50 train families, the validation and test families and a hash of the planned winners are frozen in `data/generation_config.json`; the runner refuses to run if anything there changes.

**First batch (approved 2026-12-25):** 20 train debates, one family of each category, at most $0.06 and 60 request attempts, retries included (`data/batch1_usage.jsonl`). No further generation is approved.

**Commands**
- `uv run python -m debatejudge.batch freeze` once, then `run` (paid), then `check`
- `uv run python -m debatejudge.review --file data/train.jsonl blind`, then `walk`
- `uv run python -m debatejudge.batch report` after all 20 verdicts

**Criteria of the first batch, fixed before it was generated.** All must hold before more is approved.

| When | Criterion |
|---|---|
| before review | 20 of 20 generated, within both caps |
| before review | at least 16 of 20 writer replies pass the automatic checks at once |
| before review | no structure problem; no three-word turn opening more than 4 times in 80 turns |
| before review | no similar motions across splits beyond the two pairs already judged different |
| after review | own verdict equals the planned winner in at least 16 of 20 |
| after review | opposite verdicts in at least 8 of 10 families |
| after review | at most 2 of 20 debates edited or rejected |
| after review | the longer side, and the longer closing turn (T3 or T4), win 30% to 70% of the time |

Agreement of the teacher judge with the verdicts is reported, not required. The 30-70% range is wide because the batch is small; the full set must reach 40-60%.

They differ from the criteria proposed at the start of stage 5 (17 of 20 against the plan, at most 1 narrowed motion, judge 15 of 20, length 40% to 60%) and from those of the follow-up experiment. All three sets are reported in [batch1_evaluation.md](batch1_evaluation.md). For that, `blind` asks whether a speaker changed the motion and `walk` asks about T4 credit.

**Acceptance of the whole stage**
- 100 / 20 / 30; train pairs have opposite winners; validation 10/10, test 15/15.
- Every expected output is `accepted` or `corrected` by you; acceptable alternative clashes listed for validation and test.
- Validation and test verdicts and decisions are yours alone, without AI help.
- Shortcut checks 40% to 60%; leak scan reviewed.
- Test SHA-256 recorded; model, provider, prompts and settings saved.

Pilot examples are not part of these counts.

### Stage 6: inference, CLI, baseline

**Files:** `src/debatejudge/{infer,cli}.py`, `tests/test_cli.py`, `results/baseline_val.jsonl`

**Interfaces**
- `load_judge(mode: Literal["base", "adapter"], adapter_path: Path | None) -> Judge`
- `Judge.judge(debate: Debate) -> Result` (parsed output, raw text, seconds)

**Acceptance**
- Input is a JSON file path, or the motion and four turns typed one per line.
- CLI prints base model and mode (and the adapter in adapter mode), then output and elapsed time per input, until exit.
- A missing adapter, a load error or unparseable output gives a clear message, not a traceback.
- Prompt developed on validation only, then saved with its hash and settings. Baseline results saved.

### Stage 7: full training

**Acceptance**
- Every check of stage 4, with skipped steps at most 5%.
- Checkpoints go to Drive, and a resumed run continues from the last one.
- Adapter chosen by validation results; training time, hardware, loss record, base ID and revision, tokenizer and training settings saved.

### Stage 8: test comparison

**Files:** `src/debatejudge/evaluate.py`, `tests/test_evaluate.py`, `results/`

**Interfaces**
- `make_blind_sheet(base, adapted, seed) -> (sheet, key)`
- `summarize(scores, key) -> Summary`

**Acceptance**
- Both models run once on the 30 test inputs with identical prompt, decoding, precision and session; the test hash matches.
- The sheet carries no model identity; you finish scoring before opening the key.
- Clash credit follows design section 7, including equally well supported alternatives.
- A saved report shows each test input, expected output, both predictions and their scores.
- Summary has: count, per-metric and overall scores, format validity, failed cases, average seconds per example, hardware, per-gold-side accuracy, improved / regressed / same, alternative-clash count.

### Stage 9: submission

**Acceptance**
- A fresh clone installs, passes the tests and starts the CLI.
- The saved adapter loads in a fresh process and judges new input.
- The ZIP has the three splits, generation settings, notebook, training settings, results and adapter.
- ZIP contents have no `.env`, `.git`, base weights or caches; a Drive link if the adapter is too large.
- Launch and test commands are in the program help; "What was not done" is written.
- You record the video in your own voice.

### Follow-up experiment (approved 2026-12-25)

Limit: $0.07 additional and 32 request attempts, retries included, with its own ledger
(`data/exp1_usage.jsonl`). Inputs, controlled T4 examples (`data/exp1_controls.jsonl`) and
criteria are frozen in `data/exp1_manifest.json`; the runner refuses to run if any changes.
No request is sent before the owner's blind verdicts on the six existing debates are recorded,
and the new debates are judged only after verdicts on them.

| Stage | Calls | Critical criterion |
|---|---|---|
| controls | 4 | 4/4 expected winners; consistent reasoning, no credit for new T4 arguments |
| rejudge | 6 | judge matches the owner in at least 5/6; no T4 credit |
| write | 6 | owner's verdict matches the plan in at least 5/6; no scope change |
| judge-new | 6 | judge matches the owner in at least 5/6; no T4 credit |
| repeats | 4 | same winner 4/4; semantically consistent reasoning |

    uv run python -m debatejudge.experiment verdicts
    uv run python -m debatejudge.experiment run controls
    uv run python -m debatejudge.experiment show controls
    uv run python -m debatejudge.experiment assess controls <id> pass --note "..." --by <name>
    uv run python -m debatejudge.experiment status
