"""Fake teacher and sample debates shared by the stage 3 tests."""

import json

from debatejudge.teacher import BudgetExhausted, Reply

FAMILY = {"family_id": "m001", "category": "education",
          "motion": "Schools should abolish all forms of homework."}


def turn(tag: str, words: int = 60) -> str:
    return " ".join([tag] + ["reason"] * (words - 1))


def debate_reply(prefix: str = "alpha", words=(60, 60, 60, 60)) -> str:
    return json.dumps({"turns": [turn(f"{prefix}{n}", w) for n, w in enumerate(words, 1)]})


def judge_reply(winner: str = "A") -> str:
    return json.dumps({
        "decisive_clash": "Whether homework improves learning enough to justify the lost time.",
        "reasoning": "A gives a mechanism for the harm [T1]. B never answers it [T2].",
        "winner": winner,
    })


class FakeTeacher:
    """Answers in order; an exception in the script is raised instead."""

    def __init__(self, *script):
        self.script, self.calls = list(script), []

    def complete(self, messages, **options):
        self.calls.append((messages, options))
        item = self.script.pop(0) if self.script else BudgetExhausted("out of requests")
        if isinstance(item, Exception):
            raise item
        number = len(self.calls)
        return Reply(item, f"gen-{number}", "google/gemma-4-31b-it", "PrimeIntellect",
                     100, 200, 0.0001)
