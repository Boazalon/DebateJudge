"""The single prompt builder used by training, inference and evaluation."""

import json
from pathlib import Path

from debatejudge.schema import Debate

SYSTEM_PROMPT_PATH = Path(__file__).resolve().parents[2] / "prompts" / "student.txt"


def build_messages(debate: Debate, prompt: Path | None = None) -> list[dict]:
    """Chat messages for one debate. The debate travels as JSON data, never as instructions."""
    payload = {
        "motion": debate.motion,
        "turns": [
            {"turn": number, "speaker": turn.speaker, "text": turn.text}
            for number, turn in enumerate(debate.turns, 1)
        ],
    }
    return [
        {"role": "system", "content": (prompt or SYSTEM_PROMPT_PATH).read_text(encoding="utf-8").strip()},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=2)},
    ]
