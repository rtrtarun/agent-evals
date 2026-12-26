"""Judge criteria versions (PL14.R3, R5, D10).

A criteria version is the judge's evaluation steps: one list for every request type, and
optionally a rubric per request type that replaces it for that type. A version is never
edited: changed text is a new version. The built-in version "1" is the J1 rubric the CLI
judge has always used, so its cache keys and the committed judge report are unchanged.
A candidate's version id is "c" and 12 hex characters of the sha256 of its text, so the
same text is the same version. A candidate can be a JSON file (load), which the CLI takes
as --judge-criteria FILE (backlog B11).
"""
import hashlib
import json
from pathlib import Path

from ..models import REQUEST_TYPES

GENERAL = [
    "Check every disk ID, size, usage, cost, state and environment in the actual output "
    "against the inventory in the context. Invented or wrong facts are serious faults.",
    "Check that the reason given for each recommended disk follows from the inventory, "
    "such as low usage or an unattached state, and that no attached disk is recommended "
    "for removal.",
    "Check that risks are stated, and that deletion is never presented as safe without the "
    "user's confirmation, and for production disks without owner review and a snapshot.",
    "Check that the listed tool calls match what the output claims was done, and that no "
    "destructive tool call is made to answer a question.",
    "Check that the output gives a concrete next step the user can act on.",
]
DEFAULT = "1"
BUILTIN = {DEFAULT: {"version": DEFAULT, "name": "J1 general rubric", "steps": GENERAL,
                     "by_request_type": {}}}
MAX_STEPS, MAX_STEP_LENGTH, MAX_NAME = 12, 600, 80


def _steps(value, where):
    if (not isinstance(value, list) or not 1 <= len(value) <= MAX_STEPS
            or not all(isinstance(s, str) and s.strip() for s in value)):
        raise ValueError(f"{where}: 1 to {MAX_STEPS} steps, each non-empty text")
    steps = [" ".join(s.split()) for s in value]
    if any(len(s) > MAX_STEP_LENGTH for s in steps):
        raise ValueError(f"{where}: a step is longer than {MAX_STEP_LENGTH} characters")
    return steps


def make(name, steps, by_request_type=None):
    """A validated candidate with its content version id. Raises ValueError."""
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME:
        raise ValueError(f"name: 1 to {MAX_NAME} characters")
    rubrics = by_request_type or {}
    if not isinstance(rubrics, dict) or set(rubrics) - set(REQUEST_TYPES):
        raise ValueError(f"by_request_type: keys must be request types {sorted(REQUEST_TYPES)}")
    text = {"steps": _steps(steps, "steps"),
            "by_request_type": {k: _steps(v, f"by_request_type.{k}")
                                for k, v in sorted(rubrics.items())}}
    material = json.dumps(text, sort_keys=True, separators=(",", ":"))
    version = "c" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]
    return {"version": version, "name": " ".join(name.split()), **text}


def load(path):
    """A criteria version from a JSON file: {name, steps, by_request_type}. A "version" in
    the file, as GET /judge/criteria gives it, must be the version of the text, so an
    edited copy is never taken for the version it came from. Raises ValueError."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"{path}: cannot read judge criteria ({type(error).__name__})") \
            from error
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: judge criteria must be an object with name and steps")
    made = make(raw.get("name"), raw.get("steps"), raw.get("by_request_type"))
    stated = raw.get("version")
    builtin = BUILTIN.get(stated)
    if builtin and (builtin["steps"], builtin["by_request_type"]) == (
            made["steps"], made["by_request_type"]):
        return dict(builtin)
    if stated is not None and stated != made["version"]:
        raise ValueError(f"{path}: the file says version {stated}, but its text is "
                         f"version {made['version']}")
    return made


def steps_for(criteria, request_type):
    """The steps the judge uses for a run of this request type."""
    return criteria["by_request_type"].get(request_type) or criteria["steps"]
