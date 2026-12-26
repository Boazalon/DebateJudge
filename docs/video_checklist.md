# Video: evidence and demo commands

5 to 8 minutes, your own voice. Hide keys and account details. The list follows page 10 of the
assignment.

## 1. Task and data (about 2 minutes)

| Show | Where |
|---|---|
| Task and how an output is judged | [README](../README.md), [design.md](design.md) |
| Generator name, prompts, settings | [dataset_status.md](dataset_status.md), `prompts/writer.txt`, `prompts/judge.txt`, `data/generation_config_completion.json` |
| How examples were checked | [ai_review_prompt.md](ai_review_prompt.md), [correction_examples.md](correction_examples.md) |
| One example per split, split sizes | `data/splits/` |
| Related examples kept together | one motion family lives in one split ([plan.md](plan.md)) |

```bash
wc -l data/splits/*.jsonl
```

## 2. Training (about 2 minutes)

- Base model, settings and loss: `results/final/run/report.json`
- Validation: `results/final/prompt_choice.json`, `results/final/selection.json`
- Adapter files: `results/final/adapter/`
- Logs: `results/final/logs/train.log` (say how a log helps: the step loss and skipped steps)

```bash
ls -l results/final/adapter
```

## 3. Test comparison (about 1 to 2 minutes)

- Summary at the end of `results/final/test_report.md`
- One improvement: `d-f3f7464e`. One remaining weakness: `d-c3905458`
- What it shows and what it does not: [results.md](results.md)

## 4. Fresh process with new input (about 1 to 2 minutes)

In a new Colab notebook with a T4 runtime, one cell each:

```
!git clone https://github.com/Boazalon/DebateJudge.git
%cd DebateJudge
!pip install -q uv && uv pip install --system -r requirements-colab.txt && uv pip install --system --no-deps -e .
!nvidia-smi --query-gpu=name,memory.total --format=csv
!python -m debatejudge.cli --mode adapter --adapter results/final/adapter
```

At the prompt type `docs/demo_debate.json`, which is in no split, then `exit`. Run the last cell
again with `--mode base` to show the other mode. Record the run once before the video, so that
waiting time can be cut.
