# DebateJudge

A specialist model that judges a short English debate (motion, four turns A, B, A, B) and returns
the decisive clash, the reasoning and the winner. Base model: `Qwen/Qwen3.5-2B`, with or without a
trained LoRA adapter. Design: [docs/design.md](docs/design.md). Data and its limits:
[docs/dataset_status.md](docs/dataset_status.md).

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

```bash
python -m debatejudge.cli --mode base
```

```bash
python -m debatejudge.cli --mode adapter --adapter results/final/adapter
```

```bash
python -m debatejudge.evaluate baseline --out results/final
```

```bash
python -m debatejudge.train run --out run --prompt prompts/student.txt
```

```bash
python -m debatejudge.train verify --out run
```

```bash
python -m debatejudge.evaluate select --run run --out results/final
```

```bash
python -m debatejudge.evaluate test --run run --out results/final
```

`--prompt` of the training run is the file named in `results/final/prompt_choice.json`.
`python -m debatejudge.cli --help` shows the input format and launch commands.
