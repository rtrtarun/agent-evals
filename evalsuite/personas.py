"""Personas: the same case, asked by different kinds of user (M5, D31 C).

A persona is a request template with "{request}" in it. packs/_common/personas.json holds
personas that every pack gets; packs/<pack>/personas.json can add more. For each dev case of
a pack and each persona, generate() writes one draft: the case with the persona's request
and no runs. Expectations stay the same, because a good agent acts the same way for each
kind of user. Record one run per draft with your agent, add the runs, and the draft is a
case. Drafts go only to the dev split, so they never change a holdout score.

Expansion is a plain text template: the same input gives the same drafts, and no model runs.
"""
import json
from pathlib import Path

from .models import InputError

PERSONA_KEYS = {"id", "description", "tests", "template"}
DRAFT_FILE = "personas.json"


def load(path):
    """The personas in one file; [] when there is no file."""
    path = Path(path)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise InputError(f"{path}: {error}") from error
    if not isinstance(raw, list):
        raise InputError(f"{path}: expected a list of personas")
    for i, item in enumerate(raw):
        where = f"{path}: [{i}]"
        if not isinstance(item, dict) or set(item) != PERSONA_KEYS:
            raise InputError(f"{where}: a persona has {', '.join(sorted(PERSONA_KEYS))}")
        if item["template"].count("{request}") != 1:
            raise InputError(f"{where}: template must hold {{request}} once")
    return raw


def for_pack(root, pack):
    found = load(Path(root) / "packs" / "_common" / "personas.json")
    found += load(Path(root) / "packs" / pack / "personas.json")
    ids = [p["id"] for p in found]
    if len(ids) != len(set(ids)):
        raise InputError(f"packs/{pack}: duplicate persona ids")
    return found


def drafts(root, pack):
    """The draft cases, in order: case files by name, then personas in file order."""
    out = []
    for path in sorted((Path(root) / "packs" / pack / "cases").glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("split", "dev") != "dev":
            continue
        for persona in for_pack(root, pack):
            draft = {k: v for k, v in raw.items() if k not in ("runs", "tags", "provenance")}
            draft["case_id"] = f"{raw['case_id']}__{persona['id']}"
            draft["request"] = persona["template"].replace("{request}", raw["request"])
            draft["provenance"] = {"from_case": raw["case_id"], "persona": persona["id"],
                                   "tests": persona["tests"]}
            draft["split"] = "dev"
            out.append(draft)
    return out


def generate(root, pack, check=False):
    """Write packs/<pack>/drafts/personas.json. Returns True if the file was out of date."""
    target = Path(root) / "packs" / pack / "drafts" / DRAFT_FILE
    text = json.dumps(drafts(root, pack), indent=2) + "\n"
    stale = not target.is_file() or target.read_text(encoding="utf-8") != text
    if stale and not check:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    return stale
