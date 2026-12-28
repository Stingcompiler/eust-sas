"""`make scenario` يبني السيناريو المرجعي ويفحصه، والفحص المستمر يشغّله (المراجعة 12)."""

import re
import subprocess

import yaml

from tools import schema_check

ROOT = schema_check.ROOT.parent
SCENARIO = "tests/closing/test_scenario.py"


def _make(target: str) -> str:
    return subprocess.run(
        ["make", "-n", "-C", str(ROOT), target], capture_output=True, text=True, check=True
    ).stdout


def test_scenario_command_runs_the_scenario_itself():
    command = _make("scenario")
    assert re.search(rf"pytest\b.*{re.escape(SCENARIO)}", command), command
    text = (ROOT / "backend" / SCENARIO).read_text(encoding="utf-8")
    assert "def test_scenario_step_f" in text


def test_continuous_checks_include_the_scenario():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "$(MAKE) scenario" in text[text.index("\nci:") :]
    jobs = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]
    assert "make scenario" in [step.get("run") for step in jobs["checks"]["steps"]]
