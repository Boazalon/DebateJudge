import ast
import json
import re

import pytest

from debatejudge.train import PACKAGES, ROOT

NOTEBOOK = ROOT / "notebooks" / "train_colab.ipynb"
REQUIREMENTS = ROOT / "requirements-colab.txt"


@pytest.fixture(scope="module")
def cells():
    return json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]


def code(cells):
    return ["".join(c["source"]) for c in cells if c["cell_type"] == "code"]


def test_code_cells_are_plain_python_without_saved_output(cells):
    for source in code(cells):
        ast.parse(source)
    assert all(not c["outputs"] and c["execution_count"] is None
               for c in cells if c["cell_type"] == "code")


def test_training_and_verification_are_separate_processes(cells):
    commands = re.findall(r"-m debatejudge\.train (\w+)", "\n".join(code(cells)))
    assert commands == ["run", "verify"]


def test_every_notebook_dependency_is_pinned(cells):
    lines = [line for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines()
             if line and not line.startswith("#")]
    assert all(re.fullmatch(r"[\w-]+==[\w.]+", line) for line in lines)
    pinned = {line.split("==")[0].replace("-", "_") for line in lines}
    assert pinned <= set(PACKAGES) | {"torchvision", "torchao"}
    assert {"torch", "unsloth", "unsloth_zoo", "transformers", "trl", "peft"} <= pinned
    assert "requirements-colab.txt" in "\n".join(code(cells))


def test_the_notebook_needs_no_secret(cells):
    assert not re.search(r"token|api_key|userdata", "\n".join(code(cells)), re.IGNORECASE)
