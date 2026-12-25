# Training check on a Colab T4: results

Run by the project owner on 2026-12-25 from commit `39eff74`. **Both processes passed and every acceptance criterion of stage 4 is met.** Raw reports: [report.json](../results/t4_check/report.json) and [verify.json](../results/t4_check/verify.json). The adapter was thrown away, as planned.

## What this proves, and what it does not

- It proves that `Qwen/Qwen3.5-2B` trains with LoRA on a free T4 with the pinned versions, and that the adapter saves and reloads.
- It says **nothing about judging quality**. The loss fell from 2.27 to 0.59 while the same 12 debates were seen 8 times, so memorisation explains it. No output was generated and no unseen debate was used.

## Acceptance criteria

| Criterion | Result | Evidence |
|---|---|---|
| GPU, versions and base revision logged | met | Tesla T4, 14.56 GB; 11 package versions; revision `15852e8c` |
| Loss only on the answer and end token; prefix equals the inference prompt; nothing truncated | met | checked on the trainer's own batches; training starts only if this passes. 989 to 1,071 tokens, limit 2,048 |
| Loss finite at every step | met | 24 of 24 |
| Skipped steps only among the first five | met | none skipped; loss scale stayed at 256 |
| Every LoRA `B` matrix non-zero; all 24 layers covered; only LoRA trained; no vision parameter | met | 96 modules, norms 0.080 to 0.357; 192 trainable tensors, exactly A and B of the 96 modules |
| Adapter files present, tensors finite, SHA-256 recorded | met | 6 files |
| New process: no missing or unexpected keys; logits match the trained model and differ without the adapter | met | process 2000 after 787; largest difference 0.0 to the trained model, 6.03 with the adapter disabled |
| Peak VRAM and run time recorded | met | 9.16 GB reserved; 85 s setup, 102 s training |

Checked again on the Mac from the reports and logs: the configuration is the approved one, the hashes of the training data and the prompt equal the files in commit `39eff74`, the 24 losses in the log equal those in the report, and the step and probe checks pass when recomputed. The label and tensor checks ran only on Colab; the reports hold their verdict, not the raw tensors.

## Observations

- As expected, Unsloth reported that float16 does not work for this model and switched to float32 computation.
- The first step took 42 s, later ones about 2.5 s. A full run of about 114 steps should therefore take **5 to 10 minutes** (an estimate that excludes evaluation).
- Peak memory was higher than the 5.1 GB of the official notebook, with about 5 GB to spare.
- transformers printed that its fast path for linear attention is missing. Which kernels Unsloth used afterwards is not recorded; the speed is sufficient either way.
- PEFT warns that its next release will drop transformers below 5.6. The pinned versions avoid this.
- The logs (0.4 MB, mostly progress bars) are not in the repository. SHA-256 prefixes of `train.log` and `verify.log`: `0c890065a74c0cde`, `c86aee63b0a0cee1`.
