# Follow-up experiment 1: results

Run on 2026-12-25. **Stopped at stage `rejudge`** by the frozen protocol. Stages `write`,
`judge-new` and `repeats` were not run.

## Who produced the reference labels

- **The recorded human verdicts involved AI assistance** (stated by the project owner). The
  tool and the extent were not recorded. `data/pilot_verdicts.jsonl` is left unchanged.
- They are therefore **not independent human judgements**. "Agreement with the owner" below
  means agreement with AI-assisted verdicts, and is not evidence of human-level accuracy.
- The reading-based assessments in `data/exp1_assessments.jsonl` were made by Claude, which
  also wrote the prompts and the rubric. The one borderline case was decided by the owner.

## Criteria

| Stage | Criterion | Result |
|---|---|---|
| controls | 4/4 expected winners | passed (4/4) |
| controls | consistent reasoning, no credit for new T4 arguments | passed (2/2) |
| rejudge | judge matches the verdicts in at least 5/6 | passed (5/6) |
| rejudge | no credit for new T4 arguments | **failed** (5 passed, `d-236bba46` failed) |
| write | verdict matches the plan, no scope change | not run |
| judge-new | judge matches the verdicts, no T4 credit | not run |
| repeats | same winner, consistent reasoning | not run |

`d-236bba46`: without A's school-hours claim in T3, B's curriculum-pace harm in T4 still
stands as a separate reason against the motion, and it was not in T2. The judge weighed it as
B's argument. Its winner (A) matched the verdict.

Expenditure: $0.004171 of $0.07, 10 of 32 attempts, no retries.

## Judge agreement on the same six debates

| | old judge prompt | new judge prompt |
|---|---|---|
| matches the recorded verdicts | 3/6 | 5/6 |

One run per prompt, six debates, AI-assisted reference: a promising signal, not a
measurement. Both prompts chose B in 5 of 6 debates.

## Other observations

- `d-793cdd8e` (the one disagreement): the judge did not weigh A's privacy argument, which B
  never answered.
- One control reading named the excluded T4 argument in `decisive_clash`, although the
  reasoning excluded it.
- The T4 control was an easy case: its new argument changed the subject. The failing case
  looks like a reply, which is harder.
- The new writer prompt has **not been tested**.

## Path to 12 reviewed training examples

Updated after all 12 verdicts were recorded. No new requests are needed.

- The verdicts match the plan in 11/12 and the pilot judge in 6/12. In this pilot the uneven
  winners came mostly from the judge, not from debates that failed to show the planned
  weakness. The second six verdicts have no statement about AI assistance.
- Corrections approved and applied on 2026-12-25, see `pilot_review_status.md`. Proposals:
  `data/pilot_corrections_proposed.md` (3 accept, 8 correct, 1 debate edit).
- One debate needs a change to its turns (family m033, where a speaker narrowed the motion).
  It gets a new verdict before any judgement is drafted for it.
- Before scaling beyond the pilot: the writer must not narrow the motion. The corrected
  writer prompt addresses this and is untested; the first approved, human-reviewed batch of
  the full dataset is its test. Judge errors affect review workload, not reviewed labels.
