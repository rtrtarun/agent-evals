"""PL16 Prompt and model registry link: an optional versions.json in a case folder.

A case folder may hold versions.json, mapping each version name to the prompt version and
the model that produced its runs (decision D3, extended):

    {"v1": {"prompt_version": "cleanup-prompt@3", "model": "model-a-2026-05"}}

The map records where runs came from. It never feeds grading: it is not a case, it is not
in the case hash, and no verdict reads it. It goes into the run manifest (PL4) as
"versions", so a store keeps it with the evaluation, and into comparison.json as the
entries of the two versions compared.
"""
import json
from pathlib import Path

from .models import REGISTRY_FILE, InputError

FIELDS = ("prompt_version", "model")


def parse(raw, where=REGISTRY_FILE):
    """The map, validated, with its names sorted. Raises InputError."""
    if not isinstance(raw, dict) or not raw:
        raise InputError(f"{where}: expected an object that maps version names")
    found = {}
    for name, entry in raw.items():
        if not name.strip():
            raise InputError(f"{where}: a version name is empty")
        good = (isinstance(entry, dict) and set(entry) == set(FIELDS)
                and all(isinstance(entry[f], str) and entry[f].strip() for f in FIELDS))
        if not good:
            raise InputError(f"{where}: {name!r} must be an object with prompt_version and "
                             "model, both non-empty strings, and nothing else")
        found[name] = {f: entry[f] for f in FIELDS}
    return dict(sorted(found.items()))


def load(directory):
    """The folder's map, or None when it has no versions.json."""
    path = Path(directory) / REGISTRY_FILE
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise InputError(f"{REGISTRY_FILE}: {type(error).__name__}: {error}") from error
    return parse(raw)


def pair(versions, base, new):
    """The entries for a comparison of base and new, or None without a map."""
    if versions is None:
        return None
    return {"base": versions.get(base), "new": versions.get(new)}
