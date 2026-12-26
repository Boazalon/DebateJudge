# First batch: failure analysis and repair plan

2026-12-25. 20 debates, all with the owner's blind verdict (no AI help) and a decision. The
batch **failed**; results per criterion are in [batch1_evaluation.md](batch1_evaluation.md).
This is analysis and a proposal. Nothing here was run or applied.

Limits of the evidence: 20 debates, one reviewer, one run per prompt. The readings of the
debate texts below are mine (Claude, which also wrote the prompts), made after the verdicts.

## 1. The six families without opposite verdicts

In each of them exactly one debate missed its planned winner.

| Family | Motion (short) | Missed debate | Plan → verdict | What the text shows |
|---|---|---|---|---|
| m009 | tablets replace textbooks | A, `drops_a_point`, clear | A → B | T2 does answer the "dropped" point ("interactive media is a distraction"). T3 says it was not addressed and leaves cost and hardware failure unanswered |
| m020 | right to disconnect | B, `wrong_target`, clear | B → A | A's misreading is mild, and the same turn adds a strong real rebuttal of B's alternative, which T4 does not answer |
| m035 | exempt developing countries | A, `no_weighing`, clear | A → B | the loser weighs explicitly in T4 ("makes ... economic growth irrelevant") |
| m055 | mandatory vaccination | B, `drops_a_point`, clear | B → A | A does answer the "dropped" autonomy point. T4 then claims it is "completely unaddressed", which is false |
| m091 | autonomous public transport | A, `drops_a_point`, close | A → B | T4 does answer the "dropped" routing point. T3 is mostly a complaint and answers neither safety nor cost |
| m116 | seniority over merit | A, `no_weighing`, close | A → B | the loser does not weigh, but the winner's weighing is a bare assertion and concedes talent loss |

The four families with opposite verdicts are m067, m103, m144 and m153. m103-A is rejected
(scope), so only **three families are complete**.

## 2. Why the writer missed the plan

| Grouping | Verdict matched the plan |
|---|---|
| Flaw in the loser's own claim: `weak_reason`, `overclaims` | 8 of 8 |
| Flaw that needs the loser to leave something out: `drops_a_point`, `no_weighing`, `wrong_target` | 6 of 12 |
| Margin "clear" / "close" | 6 of 10 / 8 of 10 |
| Planned winner A / B | 6 of 10 / 8 of 10 |

1. **The forbidden move still appears** (m009, m035, m055, m091). The instructions say what the
   loser must not do; the model writes a competent speaker who does it anyway. In m020 the
   loser adds a valid rebuttal that the instruction did not exclude. In m116 the flaw is there
   and the winner is too weak.
2. **The script claims the flaw happened even when it did not.** In all three failed
   `drops_a_point` debates the winner says a point was ignored. In m009 and m055 that was
   already false when said; in m091 it was true in T3 and T4 then answered the point.
3. **Nothing concrete binds the winner.** The shortfall text is turn by turn for the loser;
   for the winner there is one general sentence. In m009, m091 and m116 the winner left the
   loser's arguments unanswered or unsupported.
4. **No planning step.** Reasoning is off and the four turns are written in one pass, so
   nothing tracks which argument was answered where.
5. **Possible motion asymmetry** (hypothesis, not shown). In each failed family both debates
   went to the same side: B on m009, m035, m091, m116 and A on m020, m055. The motions A
   lost are strongly worded ones that A may not soften.

The "clear" margin had no visible effect: it did worse than "close".

## 3. The five disagreements between judge and owner

| Debate | Plan / owner / judge | What the judge did |
|---|---|---|
| m020-B | B / A / B | decided on B's T4 restatement; did not weigh A's rebuttal of B's alternative |
| m055-A | A / A / B | let an unproven prediction of distrust stand as the deciding harm |
| m055-B | B / A / B | accepted T4's false claim that autonomy was unaddressed |
| m067-A | A / A / B | accepted an unsupported "vast majority of roles" and called A's reply unsupported |
| m153-A | A / A / B | accepted T4's unargued claim that oversight requires centralised storage |

- **All five are the same direction**: owner A, judge B. The judge chose B in 17 of 20.
- When the owner chose A the judge agreed in 3 of 8; when the owner chose B, in 12 of 12.
- A judge that always answers B would have scored 12 of 20. The measured 15 is 3 above that.
- The judge prompt already forbids an advantage for speaking last and gives bare assertions
  nothing. The model does not apply either rule to T4 reliably.
- In two of the five the judge matched the plan and the owner did not. Writer and judge are
  the same model, so their agreement is not a check.

## 4. Length and closing turn

| Measure | Result | Two-sided sign test |
|---|---|---|
| Longer side wins (4 ties) | 11 of 16 (69%) | p = 0.21 |
| Longer closing turn wins (3 ties) | 12 of 17 (71%) | p = 0.14 |

- Both criteria **failed**. The sample cannot show that length itself caused anything.
- **Length is confounded with speaking order.** B's side is longer in 12 debates and A's in 4;
  T4 is longer than T3 in 16 and shorter in 1. The owner chose B in 12.
- B won 8 of 12 debates where B was longer, 3 of 4 ties and 1 of 4 where A was longer.
- The gaps are small (at most 8 words), but a model can still learn the pattern.
- The stage 5 proposal said code would choose the longer side, balanced against the winner.
  **That was never implemented.**

## 5. Repair plan

Code and tests were approved and written on 2026-12-25. **No prompt file, no data and no paid
call yet.** Each step below needs its own approval.

### 5.1 What the code does now

| Part | Behaviour |
|---|---|
| `batch.py --batch 2` | 20 debates from the next family of every category, own files, ledger and frozen settings, limits $0.06 and 60 attempts |
| `rejudge.py` | judges the debates that were not rejected with the repaired prompt and compares both judges with the verdicts; own log and ledger, $0.04 and 30 attempts |
| `batch.py select` | per family and winner one approved debate enters train, the planned one first; the others wait in reserve. Writes nothing |
| `review.py` | unchanged; `--file data/train_b2.jsonl` reviews batch 2 |

Batch 1 keeps its files, frozen settings and criteria. Selection on its real data gives 13 to
train, 6 in reserve and 1 rejected. Verdicts and decisions are only ever appended to.

Not built: replacement debates for the 7 open slots (needed only if batch 2 passes), and an
automatic check for comparison words (it would touch two debates and judge words, not meaning).
The length request is measured, not enforced, so that no filter stands between the prompt and
the result.

### 5.2 Flaw mix of batch 2

| Flaw | Batch 1 matched | Batch 1 debates | Batch 2 debates |
|---|---|---|---|
| `weak_reason` | 4 of 4 | 4 | 6 |
| `overclaims` | 4 of 4 | 4 | 6 |
| `wrong_target` | 3 of 4 | 4 | 4 |
| `no_weighing` | 2 of 4 | 4 | 2 |
| `drops_a_point` | 1 of 4 | 4 | 2 |

By judging criterion that is 12 argument quality, 6 rebuttal and 2 weighing. Each flaw is
planned equally often for both winners. Validation and test keep an even mix.

**The mix alone predicts 16.5 of 20** at the batch 1 rates (4 debates per flaw, so very
uncertain). Passing 17 of 20 with this mix therefore **does not show that the new writer prompt
helped**. It can only show that this recipe yields usable data. The alternative is the even mix
again: baseline 14, a clean comparison, and more debates that miss their plan.

### 5.3 Proposed `prompts/writer_v2.txt`

`prompts/writer.txt` with the following changes. The shortfall instructions in the code stay.

Added under "The motion":

> - Use the motion's terms in their exact meaning. Do not put a neighbouring concept in their
>   place.

Added after "The shortfall":

> The winner:
> - Gives a reason for every claim, including the comparison of impacts: what is larger, more
>   likely, harder to reverse or who is affected, and why.
> - Answers every supported argument of the loser that the speaking order lets it answer. It
>   answers first, and only then points out what the loser failed to do.
> - Says the opponent ignored or failed to answer something only when no sentence of the
>   opponent touches it.
>
> The loser:
> - Before replying, reread the loser's turns and rewrite any sentence that does what the
>   shortfall forbids, including an indirect answer and including in T4.
> - drops_a_point: the two reasons are about different subjects. No turn of the loser mentions
>   the second subject, its words or its consequences.
> - no_weighing: each turn of the loser states its own harm or benefit with a reason. No turn
>   of the loser compares: no "outweighs", "more than", "matters more", "rather than",
>   "irrelevant".
> - wrong_target: the misdirected rebuttal is the loser's only reply. It adds no second, valid
>   objection.

Added under "Form":

> - T1 presents A's case only and does not answer objections in advance.
> - "longer" names the side whose two turns hold 4 to 8 more words than the other side's, and
>   whose turn among T3 and T4 is the longer one. Every turn stays 65 to 90 words.

The last line becomes:

> Reply with one JSON object and nothing else:
> {"outline": ["A: argument in five words -> T2", "B: argument in five words -> none"],
> "turns": ["T1 text", "T2 text", "T3 text", "T4 text"]}
> Write the outline first: every supported argument with the turn that answers it, or "none".
> The turns must match it.

The outline stays in the request log. The judge and the student see only the turns.

### 5.4 Proposed `prompts/judge_v2.txt`

`prompts/judge.txt` with three additions, all the same for both sides:

> Under rebuttal: A speaker's statement that the opponent ignored, missed or misread something
> is not evidence. Check the turns it refers to and judge from their text.
>
> After the T4 paragraph: A claim in T4 earns nothing without its own reason, even though A
> cannot reply to it.
>
> Procedure, before naming the winner: identify the loser's strongest surviving argument and
> why the winner's outweighs it. If you cannot, reconsider.

### 5.5 Next experiment

| Step | Content | Paid limit | Measures |
|---|---|---|---|
| 1 | create both prompt files | none | |
| 2 | `rejudge run --batch 1` on the 19 | $0.04, 30 | **development test**, not independent. Target 17 of 19; at most one revision of the prompt after it |
| 3 | `batch freeze`, `run`, `check --batch 2` (records both prompts) | $0.06, 60 | writer, checks before review |
| 4 | owner: `blind`, then `walk`; `batch report --batch 2` | none | writer and data, old judge |
| 5 | `rejudge run --batch 2` | $0.04, 30 | **independent** test of the new judge, same debates as the old one |
| 6 | only if the writer and data criteria pass: the 7 replacements | to be proposed | |

| Change | Compared how | Limit of the comparison |
|---|---|---|
| Judge | both judges on the same batch 2 debates, against the same verdicts | 20 debates, one reviewer |
| Writer | batch 2 against batch 1, per flaw and against the 16.5 baseline | other motions and another mix; weaker evidence |

Batch 2 is generated with the unchanged judge, so the two changes are never measured together.
As proposed at the start of stage 5: if batch 2 fails too, the decision returns to the owner.

### 5.6 Criteria of batch 2

The strictest threshold of the three sets for each subject. They are frozen at step 3; batch 1
keeps its own.

| Subject | Required | Measures |
|---|---|---|
| Own verdict matches the plan | at least 17 of 20 | writer |
| Narrowed or widened motion | none | writer |
| Families with opposite verdicts | at least 8 of 10 | writer |
| Debates edited or rejected | at most 2 | writer |
| Longer side, and longer closing turn, wins | 40% to 60% | data |
| Judge matches own verdict | at least 17 of 20 | judge |
| Credit for a new T4 argument | none | judge |
| Checks before review | as for batch 1 | writer |

A writer that truly succeeds 85% of the time reaches 17 of 20 in only about 65% of batches
(70%: 11%; 90%: 87%). A miss by one is therefore possible by chance; it still counts as a miss.

## 6. Owner decisions, 2026-12-25

- **Flaw mix 6/6/4/2/2 approved.** Changing the mix is not evidence that the writer improved:
  at batch 1 rates the mix alone predicts 16.5 of 20.
- **m103-B rejected** because it is ambiguous about the motion. The blind verdict and the
  earlier correction stay in the history; the recorded help is ChatGPT in the rejection and
  Claude in raising the question. 18 debates of batch 1 are now approved: 12 enter train, 6
  are in reserve, 2 are rejected, and 8 slots are open.
- **Both repaired prompts created**; the original prompt files are unchanged.
- **Development test of the judge approved**, at most $0.04. No batch 2 and no push.

## 7. Development test of the new judge

Fixed before the run. It runs on the 18 approved debates of batch 1, the data the prompt was
written from, so it is **development, not evaluation**. Target: 17 of 18 (the planned 17 of 19,
rounded up after m103-B was rejected). Same model, seed and settings as the old judge; only the
system prompt differs. One run.

### Result: the target was missed, with no gain

| Agreement with the owner's verdict | Old judge | New judge |
|---|---|---|
| All 18 | 13 (72%) | 13 (72%) |
| Owner chose A (7) | 2 (29%) | 2 (29%) |
| Owner chose B (11) | 11 (100%) | 11 (100%) |

- Required 17 of 18. A judge that always answers B scores 11 (61%).
- Both judges answered B in 16 of 18. The new prompt fixed m020-B and broke m144-A.
- The other four disagreements keep the same reading as before: B's closing claim decides.
- 20 of 30 attempts, two of which failed and were retried. $0.007192 billed; the ledger
  counts $0.010329 of $0.04, holding the worst case for the two failed ones.
- One run each at temperature 0.2. Two flips in opposite directions may be run-to-run noise.

Reading (not shown by the test): the old prompt already states both rules the model misses, so
more instructions of the same kind are unlikely to remove the lean to B. `judge_v2.txt` is not
adopted on this evidence. The judge criterion stays as set and is unmet. The labels do not
depend on the judge, because the owner gives a blind verdict on every debate.

## 8. Owner decisions before batch 2 (2026-12-25)

- Keep the original `judge.txt`. `judge_v2.txt` and the test results are kept as a record. No
  further experiment on the teacher.
- Generate batch 2 (20 debates) with `writer_v2.txt`, the 6/6/4/2/2 mix, at most $0.06 and 60
  attempts.
- **Writer and judge are judged separately.** The judge criterion (17 of 20, no T4 credit) is
  still measured and reported, and a miss stays a miss. No result of an earlier test is changed.
- Keep every approved reviewed debate. No label is changed to reach a balance.
- Stop after the checks before review. No further generation and no push.
