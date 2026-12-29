"""Run manifest (PL4): what produced a result, kept out of report.json.

    manifest = build(cases, judge="ollama")
    manifest["case_set_hash"]      # also the dataset version id (PL12)
    changed_checks(old, new)       # check ids, and grading modules, whose code differs

The case set is hashed from the parsed cases, not the file bytes. Reformatting a file,
or checking it out with CRLF line endings, leaves the hash alone; changing what a case
says changes it. Inline cases from the HTTP API hash the same way as files.
"""
import hashlib
import inspect
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

from .checks import REGISTRY
from .judge.base import CRITERIA_VERSION
from .models import VERDICT_FREE

MANIFEST_VERSION = 2  # 2: checks_version also covers the grading modules (M1.10)

PACKAGE = Path(__file__).resolve().parent
# PL4.R1: the code that decides a verdict besides the check modules themselves: the
# verdict rule, the mock environment, tool classification and case parsing, the
# language heuristics, and the check base. Reports, the CLI, servers and MCP only show
# results and are left out. tests/test_manifest.py checks the checks import nothing else.
GRADING_MODULES = ("engine.py", "environment.py", "models.py", "attributes.py", "text.py",
                   "checks/__init__.py", "checks/base.py", "checks/generic.py",
                   # M5: the generic path for v2 cases (packs, adapters, policies)
                   "packs.py", "adapters.py", "paths.py", "policies.py", "resources.py",
                   "world.py")


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _plain(value):
    """Turn frozensets and tuples into sorted or ordered lists, so json.dumps is canonical."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (frozenset, set)):
        return sorted((_plain(v) for v in value), key=repr)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def canonical_case(case):
    """One case as canonical JSON text: sorted keys, no whitespace choices left. Tags are
    left out: they label a case and never change how it is graded (D3, extended), so
    tagging a case keeps its hash and the dataset version."""
    # pack_root (v2 cases) says where the packs are on this machine, so it is left out too.
    fields = {k: v for k, v in asdict(case).items() if k not in ("tags", "pack_root")}
    # Cost and latency (PL15) are part of what was recorded, so a run that has them hashes
    # with them; one without them hashes as it did before M4.5.
    fields["runs"] = [{k: v for k, v in run.items() if k not in VERDICT_FREE or v is not None}
                      for run in fields["runs"]]
    return json.dumps(_plain(fields), sort_keys=True, separators=(",", ":"))


def case_hash(case):
    return _sha256(canonical_case(case).encode("utf-8"))


def case_set_hash(cases):
    """Hash over every case, in case_id order. Equal cases on any machine give equal hashes."""
    return set_hash({c.case_id: case_hash(c) for c in cases})


def set_hash(hashes):
    """The case-set hash from {case_id: case_hash}, so a store can recompute it."""
    lines = [f"{case_id}\0{hashes[case_id]}\n" for case_id in sorted(hashes)]
    return _sha256("".join(lines).encode("utf-8"))


def _file_hash(path):
    return _sha256(Path(path).read_bytes().replace(b"\r\n", b"\n"))[:16]


def checks_version(root=None):
    """Each registered check id with a short hash of its module source, and each grading
    module as "evalsuite/NAME" (LF-normalised). `root` reads another copy of the package."""
    root = Path(root) if root else PACKAGE
    version = {}
    for check_id in sorted(REGISTRY, key=lambda k: (len(k), k)):
        source = Path(inspect.getsourcefile(type(REGISTRY[check_id]))).resolve()
        version[check_id] = _file_hash(root / source.relative_to(PACKAGE))
    for name in GRADING_MODULES:
        version[f"evalsuite/{name}"] = _file_hash(root / name)
    return version


def _git(args, cwd):
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                              timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def git_state(cwd=None):
    """(commit sha or None, dirty). Outside git, or without git installed: (None, False)."""
    cwd = cwd or Path(__file__).resolve().parent
    sha = _git(["rev-parse", "HEAD"], cwd)
    if sha is None:
        return None, False
    return sha, bool(_git(["status", "--porcelain"], cwd))


def build(cases, judge=None, version=None, cwd=None, versions=None, criteria_version=None):
    """The manifest for grading `cases` (Case records) with this code. `versions` is the
    case folder's version map (PL16); the manifest has it only when there is one.
    `criteria_version` is the judge's, when it is not the J1 rubric (backlog B11)."""
    sha, dirty = git_state(cwd)
    built = {
        "manifest_version": MANIFEST_VERSION,
        "code_sha": sha,
        "dirty": dirty,
        "checks_version": checks_version(),
        "case_set_hash": case_set_hash(cases),
        "judge_criteria_version": (criteria_version or CRITERIA_VERSION) if judge else None,
        "version": version,
    }
    if versions is not None:
        built["versions"] = versions
    roots = sorted({c.pack_root for c in cases if getattr(c, "pack_root", None)})
    if roots:   # v2 cases: the pack, policy and adapter files are part of the checks (PL4)
        from .packs import catalog_version
        for name, digest in catalog_version(roots[0]).items():
            built["checks_version"][name] = digest
    return built


def changed_checks(old, new):
    """Check ids and grading modules added, removed or changed between two manifests."""
    a, b = old["checks_version"], new["checks_version"]
    return sorted(set(a) ^ set(b) | {k for k in set(a) & set(b) if a[k] != b[k]},
                  key=lambda k: (len(k), k))


def check_comparable(old, new, allow_check_change=False):
    """PL4.R2: refuse to compare results graded by different check code, unless allowed.

    Returns the changed check ids (empty when the checks are the same)."""
    changed = changed_checks(old, new)
    if changed and not allow_check_change:
        raise ValueError(f"the checks differ between the two evaluations: {', '.join(changed)}. "
                         "Pass allow_check_change to compare anyway.")
    return changed


def write(manifest, out_dir):
    path = Path(out_dir) / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8", newline="\n")
    return path
