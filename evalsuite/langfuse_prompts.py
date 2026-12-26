"""PL16.R1: read a version map from Langfuse prompt management (backlog B5).

    python -m evalsuite versions --from-langfuse PROMPT [--label v1 ...] [--out FILE]

Each label on a version of the prompt names a version of the assistant. The entry is that
prompt version and the model in its config:

    label "v2" on version 7 of "disk-cleanup", config {"model": "m-2026-03"}
      -> {"v2": {"prompt_version": "disk-cleanup@7", "model": "m-2026-03"}}

The command writes the map to versions.json (registry.py), so runs, ingest and the service
read a file, never the network: the same files give the same results. Optional, like the
export: pip install -r requirements-langfuse.txt and LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY
and LANGFUSE_BASE_URL. The client is passed in, so tests use a fake.
"""
from . import registry
from .models import InputError

SKIPPED_LABELS = ("latest",)   # Langfuse puts it on the newest version by itself
MAX_VERSIONS = 200             # bounds the calls one map makes


def _versions(client, prompt):
    page = 1
    while True:
        found = client.api.prompts.list(name=prompt, page=page, limit=50)
        for meta in found.data:
            if meta.name == prompt:
                return sorted(meta.versions)
        if page >= getattr(found.meta, "total_pages", page):
            raise InputError(f"Langfuse has no prompt named {prompt!r}")
        page += 1


def version_map(client, prompt, labels=None):
    """{version name: {prompt_version, model}} from the labels on the prompt's versions.
    labels, if given, keeps only those names and requires each of them. Raises InputError."""
    versions = _versions(client, prompt)
    if len(versions) > MAX_VERSIONS:
        raise InputError(f"{prompt!r} has {len(versions)} versions; the map reads at most "
                         f"{MAX_VERSIONS}")
    found, wanted = {}, set(labels or ())
    for number in versions:
        version = client.api.prompts.get(prompt, version=number)
        for label in sorted(set(version.labels or ()) - set(SKIPPED_LABELS)):
            if wanted and label not in wanted:
                continue
            model = (version.config or {}).get("model") if isinstance(version.config, dict) \
                else None
            if not isinstance(model, str) or not model.strip():
                raise InputError(f"version {number} of {prompt!r} (label {label!r}) has no "
                                 "model in its config; add config.model in Langfuse")
            found[label] = {"prompt_version": f"{prompt}@{number}", "model": model}
    missing = sorted(wanted - set(found))
    if missing:
        raise InputError(f"no version of {prompt!r} has the label {missing[0]!r}")
    if not found:
        raise InputError(f"no version of {prompt!r} has a label to use as a version name")
    return registry.parse(found, f"Langfuse prompt {prompt!r}")
