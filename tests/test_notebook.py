import ast
import json
import re
import subprocess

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
        ast.parse(re.sub(r"^!.*$", "pass", source, flags=re.MULTILINE))
    assert all(not c["outputs"] and c["execution_count"] is None
               for c in cells if c["cell_type"] == "code")


def test_training_and_verification_are_separate_processes(cells):
    commands = re.findall(r"-m debatejudge\.train (\w+)", "\n".join(code(cells)))
    assert commands == ["run", "verify"]


def test_the_steps_are_in_order_and_the_test_split_comes_last(cells):
    source = "\n".join(code(cells))
    assert re.findall(r"-m debatejudge\.(evaluate \w+|train \w+|cli)", source) == [
        "evaluate baseline", "train run", "train verify", "evaluate select", "cli",
        "evaluate test"]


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
    assert "OPENROUTER" not in "\n".join(code(cells))


def test_running_the_notebook_again_uses_the_latest_code(cells, tmp_path):
    def sh(command, log=None):
        subprocess.run(command, shell=True, check=True, capture_output=True)

    def publish(text):
        (origin / "code.py").write_text(text, encoding="utf-8")
        sh(f"git -C {origin} add . && git -C {origin} -c user.name=t -c user.email=t@t "
           f"-c commit.gpgsign=false commit -qm {text}")

    origin, repo = tmp_path / "origin", tmp_path / "repo"
    sh(f"git init -q -b main {origin}")
    [source] = [c for c in code(cells) if "git clone" in c]
    source = re.sub(r"https://\S+\.git", f"file://{origin}", source)
    for text in ("old", "new"):
        publish(text)
        exec(source, {"REPO": repo, "sh": sh})
        assert (repo / "code.py").read_text(encoding="utf-8") == text
        (repo / "code.py").write_text("edited in the session", encoding="utf-8")
