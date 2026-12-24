# DebateJudge: implementation plan

Status: **approved on 2026-12-24**; stages 1 and 2 implemented and reviewed; the motion bank was approved on 2026-12-24 ([motion_review.md](motion_review.md)). Stage 3 has not started. Spec: [design.md](design.md). Read both.

**Goal:** a Python CLI that judges short debates with `Qwen/Qwen3.5-2B`, with and without a trained LoRA adapter, plus an honest comparison of the two.

**Architecture:** one package under `src/debatejudge/`. Data generation and tests run on the Mac and need no GPU. Training and model inference run on Colab, which clones the public repository. One prompt builder serves training, evaluation and the CLI.

**Stack:** Python 3.12 with `uv`, standard `logging`, `pytest`, `httpx` for OpenRouter; Unsloth and transformers v5 on Colab.

## Global rules

- Boaz Alon is the sole Git author. No AI co-author lines.
- Commit and push only with approval, at the end of each stage.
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
- Zero paid calls; request count and balance recorded.

*If the free endpoint refuses requests because of an account data-policy setting (not verified), changing it is your decision.*

### Stage 4: training feasibility gate

**Files:** `src/debatejudge/train.py`, `notebooks/train_colab.ipynb`, `tests/test_train_checks.py`

**Interfaces**
- `train_adapter(config: TrainConfig) -> RunReport`
- `check_labels(batch, tokenizer, prompt_ids, expected_json) -> list[str]`
- `verify_adapter(path: Path, report: RunReport) -> list[str]`, run in a fresh process

Uses only the 12 pilot examples and a draft prompt, about 24 optimizer steps. The adapter is thrown away.

**Acceptance (all required; a falling loss alone does not pass)**
- GPU, library versions and base revision are logged.
- Labels: only the answer and end token are unmasked; the prefix equals the inference prompt; nothing truncated.
- Loss finite at every step.
- Skipped steps only among the first five; every LoRA `B` matrix is non-zero.
- Adapter files present, tensors finite, SHA-256 recorded.
- Fresh process: no missing or unexpected keys; probe logits match the trained model and differ with the adapter disabled.
- Peak VRAM and run time recorded.

**Fail:** stop. No full dataset until you choose a way forward.

### Stage 5: full dataset

**Files:** `data/{train,val,test}.jsonl`, `data/generation_config.json`

**Acceptance**
- 150 / 20 / 30; train pairs have opposite winners; validation 10/10, test 15/15.
- Every expected output is `accepted` or `corrected` by you; acceptable alternative clashes listed for validation and test.
- Shortcut checks 40% to 60%; leak scan reviewed.
- Test SHA-256 recorded; model, provider, prompts and settings saved.

Pilot examples stay only if the generation prompts did not change.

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
