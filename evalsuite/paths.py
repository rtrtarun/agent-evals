"""PL43: the small path syntax that adapters use to find a call's targets.

    read("$.case_id", {"case_id": "T-1"})            # ["T-1"]
    read("$.ids[*]", {"ids": ["a", "b"]})            # ["a", "b"]
    read("$.target.id", {"target": {"id": "x"}})     # ["x"]

Only three forms are accepted: `$.field`, `$.a.b` and `$.list[*]` (the last step only).
Every other form is refused when the adapter loads, so an adapter can never run code.
A value that is a list gives each item; a string or number gives itself; a missing field
gives nothing.
"""
import re

from .models import InputError

_STEP = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


def parse(path):
    """The steps of a path, as (names, each). Raises InputError for any other syntax."""
    if not isinstance(path, str) or not path.startswith("$."):
        raise InputError(f"target path {path!r} must start with '$.'")
    body, each = path[2:], False
    if body.endswith("[*]"):
        body, each = body[:-3], True
    names = body.split(".")
    if not all(_STEP.fullmatch(n) for n in names):
        raise InputError(f"target path {path!r}: only $.field, $.a.b and $.list[*] are supported")
    return tuple(names), each


def read(path, arguments):
    """The values at `path` in a call's arguments, as a list of strings."""
    names, each = parse(path)
    value = arguments
    for name in names:
        if not isinstance(value, dict) or name not in value:
            return []
        value = value[name]
    items = value if isinstance(value, list) else [value]
    if not each and isinstance(value, list):
        items = value   # "$.ids" on a list gives its items too: a target is never a list
    return [str(v) for v in items if isinstance(v, (str, int, float)) and not isinstance(v, bool)]
