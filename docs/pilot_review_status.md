# Pilot review: status and provenance (2026-12-25)

`data/pilot.jsonl` is the generated pilot and is never written. Reviewed examples are in
`data/pilot_reviewed.jsonl`; only `accepted` and `corrected` ones may be used for training.

All 12 are reviewed and `corrected` or `accepted`; `review check` reports no problems.
Expected winners: 6 A, 6 B, opposite within each of the 6 families. The owner then reviewed all
12 with ChatGPT assistance, accepted every winner and decisive clash, and revised five
reasonings (`pilot-m019-B`, `m060-B`, `m114-B`, `m147-A`, `m147-B`).

## Who wrote what

- **Debates:** the teacher model. One turn (T3 of `d-38591eb0`) was rewritten by Claude.
- **Reasonings:** 7 drafted by Claude; 5 recommended by the owner with ChatGPT assistance.
  None of the final training targets is wholly the teacher model's.
- **Winners:** each agrees with the verdict on the current text. The drafted judgements were
  written to agree with the verdicts, so they are not an independent check of them.
- **Verdicts:** the first six were recorded with AI assistance (tool and extent not recorded).
  For the next six no statement was made. The one on the edited `d-38591eb0` used ChatGPT; its
  record says `none`, corrected in `pilot_verdict_addenda.jsonl`.

## History

- `pilot_verdicts.jsonl`: append-only; each verdict holds the debate text it was given on.
  A verdict applies only to that version.
- `pilot_verdict_addenda.jsonl`: the completed reason for `d-1cf678c6` and the corrected
  AI assistance of the `d-38591eb0` verdict.
- `pilot_decisions.jsonl`: append-only; each decision with the example before and after it,
  and the AI assistance.
- `pilot_corrections_proposed.{md,json}`: the list as approved (`d-0ad3ce73` was afterwards
  also normalized, on the owner's instruction).

## Stage 3 acceptance

| Criterion | State |
|---|---|
| A judge disagreement reaches review and is never dropped | met (tests) |
| A stopped run resumes without duplicates or losses | met (tests) |
| 12 debates from 6 train families pass the automatic checks | met |
| Opposite winners in each family | met |
| All 12 expected outputs reviewed by the owner, including reasoning | met (with ChatGPT assistance) |
| Request count and balance recorded | 31 of 32 attempts, $0.008033 with reservations ($0.006608 billed) in `stage3_usage.jsonl`; account balance only in the local, untracked session file |

Session files (`data/*sessions.jsonl`) are excluded from Git: they hold account usage and limits.

## Before stage 4

- The side with more words wins 8 of the 10 debates whose sides differ in length. The 40-60%
  target applies to the full 200; check every batch.
- The training targets were written by other AI models than the teacher, and verdicts were
  partly AI-assisted. Report this, and confirm the course and provider terms allow it.
- The edit of `d-38591eb0` strengthened A, and its T4 environmental argument got no credit
  under the removal test; a reader could disagree.
- The corrected writer prompt is untested, and the follow-up experiment failed its T4 criterion.
