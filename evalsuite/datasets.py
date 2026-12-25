"""Dataset versions and splits (PL12).

A dataset version is the case-set hash from the manifest: it is immutable by
construction, since editing any case gives a new hash (PL12.R1).

    load_at("cases")                  # a folder
    load_at("main:cases")             # the folder as committed at a git revision
    diff(load_at("v1-tag:cases"), load_at("cases"))
    holdout_ids(cases)                # PL12.R4: never use these as tuning or synthetic examples
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

from .manifest import case_hash, case_set_hash, set_hash
from .models import InputError, load_cases


def holdout_ids(cases):
    """Case ids in the holdout split. Exports and generators must leave these out."""
    return sorted(c.case_id for c in cases if c.split == "holdout")


def split_counts(cases):
    counts = {}
    for case in cases:
        counts[case.split] = counts.get(case.split, 0) + 1
    return dict(sorted(counts.items()))


def version(cases):
    """The dataset version id and its split counts."""
    return {"version": case_set_hash(cases), "cases": len(cases), "splits": split_counts(cases)}


def members(cases):
    """{case_id: {"hash", "split"}}: what a store keeps to diff versions without the files."""
    return {c.case_id: {"hash": case_hash(c), "split": c.split} for c in cases}


def diff(old, new):
    """PL12.R5: which cases were added, removed or changed between two case sets."""
    return diff_hashes({c.case_id: case_hash(c) for c in old},
                       {c.case_id: case_hash(c) for c in new})


def diff_hashes(a, b):
    """diff() over {case_id: case_hash} maps."""
    return {
        "from": set_hash(a), "to": set_hash(b),
        "added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
        "changed": sorted(k for k in set(a) & set(b) if a[k] != b[k]),
    }


def _git(args, cwd):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=False)
    if done.returncode:
        raise InputError(f"git {' '.join(args)}: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def _extract(rev, folder):
    """Write the case files of `folder` at `rev`, and the inventory files they reference,
    into a temporary copy of the repository layout. Returns (tmp root, case folder)."""
    folder = Path(folder).resolve()
    top = Path(_git(["rev-parse", "--show-toplevel"], folder.parent).decode().strip())
    rel = PurePosixPath(folder.relative_to(top).as_posix())
    tmp = Path(tempfile.mkdtemp(prefix="evalsuite-"))
    names = _git(["ls-tree", "-r", "--name-only", rev, "--", str(rel)], top).decode().split("\n")
    for name in (n for n in names if n.endswith(".json")):
        data = _git(["show", f"{rev}:{name}"], top)
        target = tmp / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        ref = json.loads(data).get("inventory_ref") if data.strip().startswith(b"{") else None
        if ref:
            ref_path = PurePosixPath(*_normalise(PurePosixPath(name).parent / ref).parts)
            ref_target = tmp / str(ref_path)
            if not ref_target.exists():
                ref_target.parent.mkdir(parents=True, exist_ok=True)
                ref_target.write_bytes(_git(["show", f"{rev}:{ref_path}"], top))
    return tmp, tmp / str(rel)


def _normalise(path):
    parts = []
    for part in path.parts:
        if part == "..":
            if not parts:
                raise InputError(f"inventory_ref leaves the repository: {path}")
            parts.pop()
        elif part != ".":
            parts.append(part)
    return PurePosixPath(*parts)


def load_at(spec):
    """Load cases from a folder, or from `REV:FOLDER` as committed at a git revision."""
    rev, sep, folder = str(spec).rpartition(":")
    if not sep or not rev or (len(rev) == 1 and rev.isalpha()):  # no revision, or a drive letter
        return load_cases(spec)
    tmp, cases_dir = _extract(rev, folder or "cases")
    try:
        return load_cases(cases_dir)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
