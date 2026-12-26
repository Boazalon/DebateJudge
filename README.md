# DebateJudge

A specialist model that judges a short English debate (motion, four turns A, B, A, B) and returns
the decisive clash, the reasoning and the winner. Base model: `Qwen/Qwen3.5-2B`, with or without a
trained LoRA adapter. Design: [docs/design.md](docs/design.md). Data and its limits:
[docs/dataset_status.md](docs/dataset_status.md).

## Results

On the 30 frozen test debates (Colab T4, one run):

| | Base | With adapter |
|---|---|---|
| Correct winner | 18/30 | 21/30 |
| Gold A / gold B correct | 1/13, 17/17 | 7/13, 14/17 |
| Strictly valid format | 0/30 | 22/30 |
| Seconds per debate | 4.93 | 7.36 |

The gain is small and the labels are AI labels: see [docs/results.md](docs/results.md) for the
evidence and the limits. The evaluated adapter is in `results/final/adapter`.

## Install and test (no GPU)

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
git clone https://github.com/Boazalon/DebateJudge.git
```

```bash
cd DebateJudge && uv sync
```

```bash
uv run pytest
```

The data is already in `data/splits/`. Only data generation needs a key (`.env`, see
`.env.example`); training, the CLI and evaluation need none.

## Train and compare (Google Colab, T4)

Open [notebooks/train_colab.ipynb](notebooks/train_colab.ipynb) in Colab, choose a T4 runtime and
run the cells in order: tests, baseline prompt on validation, one training run, reload check,
checkpoint choice on validation, CLI, and one comparison on the frozen test split.

## Commands (CUDA GPU)

The evaluation commands write to `results/rerun`, so the recorded results stay as they are.

```bash
python -m debatejudge.cli --mode base
```

```bash
python -m debatejudge.cli --mode adapter --adapter results/final/adapter
```

```bash
python -m debatejudge.evaluate baseline --out results/rerun
```

```bash
python -m debatejudge.train run --out run --prompt prompts/student.txt
```

```bash
python -m debatejudge.train verify --out run
```

```bash
python -m debatejudge.evaluate select --run run --out results/rerun
```

```bash
python -m debatejudge.evaluate test --run run --out results/rerun
```

`--prompt` of the training run is the file named in `prompt_choice.json` of the baseline run.
`python -m debatejudge.cli --help` shows the input format and launch commands.
