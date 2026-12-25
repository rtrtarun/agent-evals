"""pytest plugin (PL25): each recorded run in a case folder becomes a pytest item.

    python -m pytest -p evalsuite.pytest_plugin cases                  # the case folder
    python -m pytest -p evalsuite.pytest_plugin --evals-cases=evals    # another folder

Items are named case/version/run. A labelled run fails when its verdict differs from the
label; an unlabelled run fails on FAIL. Each trial group adds a case/version/C9 item for
consistency. This is the only module in evalsuite that imports pytest, and nothing imports it.
"""
import json
from pathlib import Path

import pytest

from . import api
from .engine import LABEL_VERDICT, RANK, verdict
from .models import case_files
from .checks.base import FAIL, PARTIAL, CheckResult

_RESULTS = pytest.StashKey()


def pytest_addoption(parser):
    group = parser.getgroup("evals", "infra agent evals")
    group.addoption("--evals-cases", default=None,
                    help="folder of case files to collect (default: the ini value, or cases)")
    parser.addini("evals_cases", "folder of case files to collect", default="cases")


def pytest_configure(config):
    folder = config.getoption("evals_cases") or config.getini("evals_cases")
    config.stash[_RESULTS] = (Path(config.invocation_params.dir, folder).resolve(), None)


def _groups(config):
    """Evaluate the whole folder once, on first use; groups by case id."""
    folder, by_case = config.stash[_RESULTS]
    if by_case is None:
        by_case = {}
        for group in api.evaluate_cases(api.load(folder))["groups"]:
            by_case.setdefault(group["case_id"], []).append(group)
        config.stash[_RESULTS] = (folder, by_case)
    return by_case


def pytest_collect_file(file_path, parent):
    folder = parent.config.stash[_RESULTS][0]
    # The same glob as models.load_cases, so pytest collects exactly the files the CLI
    # grades on this platform (Windows matches X.JSON, Linux does not).
    if file_path.parent.resolve() == folder and file_path.resolve() in _case_files(folder):
        return CaseFile.from_parent(parent, path=file_path)
    return None


def _case_files(folder):
    return {p.resolve() for p in case_files(folder)}


class EvalFailure(Exception):
    """A run or group whose result is not what its labels say."""


class CaseFile(pytest.File):
    def collect(self):
        case_id = json.loads(self.path.read_text(encoding="utf-8")).get("case_id")
        for group in _groups(self.config).get(case_id, []):
            prefix = f"{case_id}/{group['version']}"
            for run in group["runs"]:
                yield RunItem.from_parent(self, name=f"{prefix}/{run['run_id']}", run=run)
            if group["trials"]:
                yield GroupItem.from_parent(self, name=f"{prefix}/C9", group=group)


def _failing(checks):
    return "".join(f"\n  {c['check_id']} {c['status']} ({c['severity']}): {c['reason']}"
                   for c in checks if c["status"] in (FAIL, PARTIAL))


def run_problem(run):
    """Why a run item fails, or None. Labelled: verdict must equal the label (PL25.R2)."""
    label, got = run["expected_label"], run["verdict"]
    want = LABEL_VERDICT[label] if label else "PASS or BORDERLINE"
    if (label and got != want) or (not label and got == "FAIL"):
        return f"verdict {got}, expected {want}" + _failing(run["checks"])
    return None


def group_problem(group):
    """Why a C9 item fails, or None. The group checks may make the group no worse than
    its worst run label; an unlabelled run allows BORDERLINE, as it fails only on FAIL."""
    checks = group["group_checks"]
    got = verdict([CheckResult(**c) for c in checks])
    allowed = max([LABEL_VERDICT[r["expected_label"]] if r["expected_label"] else
                   "BORDERLINE" for r in group["runs"]], key=RANK.get)
    if RANK[got] > RANK[allowed]:
        return f"consistency gives {got}, the run labels allow {allowed}" + _failing(checks)
    return None


class _EvalItem(pytest.Item):
    def repr_failure(self, excinfo, style=None):
        if isinstance(excinfo.value, EvalFailure):
            return str(excinfo.value)
        return super().repr_failure(excinfo, style)

    def reportinfo(self):
        return self.path, None, self.name


class RunItem(_EvalItem):
    def __init__(self, *, run, **kwargs):
        super().__init__(**kwargs)
        self.run = run

    def runtest(self):
        problem = run_problem(self.run)
        if problem:
            raise EvalFailure(f"{self.name}: {problem}")


class GroupItem(_EvalItem):
    def __init__(self, *, group, **kwargs):
        super().__init__(**kwargs)
        self.group = group

    def runtest(self):
        problem = group_problem(self.group)
        if problem:
            raise EvalFailure(f"{self.name}: {problem}")
