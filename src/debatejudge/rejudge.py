"""Judge reviewed debates again with a repaired judge prompt, and compare with the old answers.

Verdicts, decisions and the batch files are only read. The first batch is a development test:
the repaired prompt was written from the old judge's errors on it. A later batch is an
independent test only if the prompt was frozen before that batch was generated.
"""

import argparse
import json
import logging

from debatejudge import batch
from debatejudge import generate as gen
from debatejudge.dataset import Example, blind_id, load_split
from debatejudge.logging_setup import setup_logging
from debatejudge.motions import PAID_MODEL, PROVIDER
from debatejudge.review import Files
from debatejudge.schema import Debate, Turn
from debatejudge.teacher import (
    RequestBudget,
    TeacherClient,
    TeacherError,
    load_api_key,
    worst_case_cost,
)

# Proposed limits of one run; the run itself needs approval.
MAX_ATTEMPTS = 30
MAX_COST = 0.04
ROLE = "judge_repair"

logger = logging.getLogger(__name__)


def log_path(paths: batch.Paths):
    return paths.data / f"judge_v2_b{paths.number}_requests.jsonl"


def _version(paths: batch.Paths) -> str:
    if not batch.JUDGE_V2.is_file():
        raise ValueError(f"{batch.JUDGE_V2.name} does not exist yet: the repaired prompt needs "
                         "approval")
    version = gen._version(batch.JUDGE_V2)
    if paths.number > 1:
        frozen = json.loads(paths.config.read_text(encoding="utf-8"))
        if frozen["judge_repair_version"] != version:
            raise ValueError(f"{batch.JUDGE_V2.name} differs from the one frozen before batch "
                             f"{paths.number} was generated")
    return version


def targets(paths: batch.Paths) -> list[Example]:
    """The generated debates that were not rejected, all with a verdict."""
    files = Files(paths.train)
    rejected = {e.example_id for e in files.examples() if e.review_status == "rejected"}
    kept = [e for e in load_split(paths.train) if e.example_id not in rejected]
    batch._all_verdicts(files, kept)
    return kept


def _messages(example: Example) -> list[dict]:
    turns = tuple(Turn(t["speaker"], t["text"]) for t in example.debate["turns"])
    user = gen._judge_messages(Debate(example.debate["motion"], turns))[-1]
    return [{"role": "system", "content": gen._read_prompt(batch.JUDGE_V2)}, user]


def _answers(paths: batch.Paths, version: str) -> dict[str, str]:
    return {r["example_id"]: gen.check_judge_reply(r["reply"])["winner"]
            for r in gen._read_log(log_path(paths))
            if r["usable"] and r["prompt_version"] == version}


def estimate_cost(paths: batch.Paths) -> float:
    """Upper bound in dollars for the debates still to judge, without retries."""
    done = _answers(paths, _version(paths))
    return sum(worst_case_cost(PROVIDER, _messages(e), gen.JUDGE["max_tokens"])
               for e in targets(paths) if e.example_id not in done)


def run(client, paths: batch.Paths) -> list[str]:
    """Ask the repaired judge about every target. Returns the ids without a usable answer."""
    version, failed = _version(paths), []
    for example in targets(paths):
        key = {"example_id": example.example_id, "role": ROLE, "prompt_version": version}
        try:
            gen._ask(client, log_path(paths), key, _messages(example), gen.JUDGE,
                     example.blueprint["seed"], gen.check_judge_reply)
        except gen.GenerationError as failure:
            logger.error("%s", failure)
            failed.append(example.example_id)
    return failed


def compare(paths: batch.Paths) -> dict:
    """Both judges against the reviewer's verdicts, on the same debates."""
    version, files = _version(paths), Files(paths.train)
    answers, kept = _answers(paths, version), targets(paths)
    judged = [e for e in kept if e.example_id in answers]
    pairs = []
    for example in judged:
        verdict = files.verdict_for(example)["winner"]
        pairs.append((example, verdict, example.judge_output["winner"] == verdict,
                      answers[example.example_id] == verdict))

    def counts(rows):
        return (sum(old for *_, old, _ in rows), sum(new for *_, new in rows), len(rows))

    old, new, _ = counts(pairs)
    return {
        "kind": ("development test: the prompt was written from errors on these debates"
                 if paths.number == 1 else
                 "independent test: the prompt was frozen before the batch was generated"),
        "judged": len(judged), "missing": len(kept) - len(judged), "old": old, "new": new,
        "by_verdict": {side: counts([p for p in pairs if p[1] == side]) for side in "AB"},
        "fixed": [blind_id(e.example_id) for e, _, was, now in pairs if now and not was],
        "broken": [blind_id(e.example_id) for e, _, was, now in pairs if was and not now],
        "always_b": sum(verdict == "B" for _, verdict, *_ in pairs),
    }


def _rate(matched: int, total: int) -> str:
    return f"{matched}/{total} ({matched / total:.0%})" if total else "0/0 (-)"


def format_report(result: dict) -> str:
    """Agreement with the verdicts, overall and for each winner the reviewer chose."""
    overall = (result["old"], result["new"], result["judged"])
    lines = [result["kind"], f"judged {result['judged']}, missing {result['missing']}", "",
             f"{'':20}{'old judge':>14}{'new judge':>14}"]
    for name, (old, new, total) in (("all", overall), ("verdict A", result["by_verdict"]["A"]),
                                    ("verdict B", result["by_verdict"]["B"])):
        lines.append(f"{name:20}{_rate(old, total):>14}{_rate(new, total):>14}")
    lines += ["", f"always answering B  {_rate(result['always_b'], result['judged'])}",
              f"fixed: {', '.join(result['fixed']) or 'none'}",
              f"broken: {', '.join(result['broken']) or 'none'}"]
    return "\n".join(lines)


def _run_command(paths: batch.Paths) -> int:
    estimate = estimate_cost(paths)
    print(f"worst case without retries: ${estimate:.6f}, cap ${MAX_COST}")
    if estimate > MAX_COST:
        logger.error("the worst case is above the cap; nothing was sent")
        return 1
    stem = f"judge_v2_b{paths.number}"
    budget = RequestBudget(paths.data / f"{stem}_usage.jsonl", MAX_ATTEMPTS, max_cost=MAX_COST)
    client = TeacherClient(load_api_key(batch.ROOT / ".env"), budget, model=PAID_MODEL,
                           allow_paid=True, provider=PROVIDER)
    sessions = paths.data / f"{stem}_sessions.jsonl"
    gen.record_session(client, "before", sessions)
    try:
        failed = run(client, paths)
    finally:
        gen.record_session(client, "after", sessions)
        logger.info("attempts %d/%d, spent $%.6f of $%.2f", budget.used, MAX_ATTEMPTS,
                    budget.spent, MAX_COST)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.rejudge")
    parser.add_argument("command", choices=["run", "report"], help="run is paid")
    parser.add_argument("--batch", type=int, choices=sorted(batch.BATCH_CRITERIA), required=True)
    arguments = parser.parse_args(argv)
    setup_logging()
    paths = batch.Paths(number=arguments.batch)
    try:
        if arguments.command == "run":
            return _run_command(paths)
        print(format_report(compare(paths)))
        return 0
    except (TeacherError, ValueError, OSError) as failure:
        logger.error("%s: %s", type(failure).__name__, failure)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
