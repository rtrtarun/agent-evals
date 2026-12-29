"""PL43: adapters map one system's tools onto capabilities.

    adapters/<system>.json
    {"system": "support-desk", "version": "1", "domain": "support",
     "connector": {"kind": "trace_only"},
     "tools": [{"tool": "close_case", "capability": "ticket.close", "targets": ["$.case_id"]}]}

An agent's own tool names live only here. Cases, checks and policies name capabilities.
A tool that the adapter does not map resolves to the effect class `destructive`, as an
unknown tool does in the v1 checks. Only the `trace_only` connector does anything in M5;
`http`, `mcp` and `cli` are validated and stored for M7.
"""
import json
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .models import InputError

CONNECTORS = ("trace_only", "http", "mcp", "cli")


@dataclass(frozen=True)
class ToolMap:
    tool: str
    capability: str
    targets: tuple = ()


@dataclass(frozen=True)
class Adapter:
    system: str
    version: str
    domain: str
    connector: dict
    tools: dict           # tool name -> ToolMap


@dataclass(frozen=True)
class Resolved:
    """One recorded call, as the generic checks see it."""
    step: int
    tool: str
    capability: str       # None when the adapter does not map the tool
    effect: str
    targets: tuple        # resource ids, as recorded
    status: str
    call: object          # the ToolCall

    @property
    def ok(self):
        return self.status == "ok"

    def touches(self, resource_id):
        return resource_id.casefold() in {t.casefold() for t in self.targets}


def _require(condition, message):
    if not condition:
        raise InputError(message)


def parse(raw, where, capabilities):
    """An Adapter from parsed JSON. `capabilities` maps each known capability to its pack."""
    _require(isinstance(raw, dict), f"{where}: expected an object")
    unknown = set(raw) - {"system", "version", "domain", "connector", "tools", "description"}
    _require(not unknown, f"{where}: unknown keys {sorted(unknown)}")
    for key in ("system", "version", "domain", "tools"):
        _require(key in raw, f"{where}: missing {key}")
    connector = raw.get("connector", {"kind": "trace_only"})
    _require(isinstance(connector, dict) and connector.get("kind") in CONNECTORS,
             f"{where}: connector.kind must be one of {', '.join(CONNECTORS)}")
    tools = {}
    for index, entry in enumerate(raw["tools"]):
        ewhere = f"{where}: tools[{index}]"
        _require(isinstance(entry, dict) and set(entry) <= {"tool", "capability", "targets"},
                 f"{ewhere}: a tool entry has tool, capability and targets only")
        tool, cap = entry.get("tool"), entry.get("capability")
        _require(isinstance(tool, str) and tool, f"{ewhere}: tool must be a non-empty string")
        _require(tool not in tools, f"{ewhere}: tool {tool!r} is mapped twice")
        _require(cap in capabilities, f"{ewhere}: unknown capability {cap!r}")
        targets = entry.get("targets", [])
        _require(isinstance(targets, list), f"{ewhere}: targets must be a list of paths")
        for path in targets:
            paths.parse(path)   # refuses all other syntax (PL43.T3)
        tools[tool] = ToolMap(tool, cap, tuple(targets))
    return Adapter(raw["system"], str(raw["version"]), raw["domain"], dict(connector), tools)


def load_folder(folder, capabilities):
    """{system: Adapter} for every adapters/*.json. The file name must be the system name."""
    folder = Path(folder)
    found = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as error:
            raise InputError(f"adapters/{path.name}: {type(error).__name__}: {error}") from error
        adapter = parse(raw, f"adapters/{path.name}", capabilities)
        _require(adapter.system == path.stem,
                 f"adapters/{path.name}: system must be the file name {path.stem!r}")
        found[adapter.system] = adapter
    return found


def resolve(adapter, catalog, calls):
    """Each ToolCall as a Resolved call. An unmapped tool is destructive (PL43.T2)."""
    resolved = []
    for call in calls:
        entry = adapter.tools.get(call.name)
        if entry is None:
            resolved.append(Resolved(call.step, call.name, None, "destructive", (), call.status, call))
            continue
        cap = catalog.capability(entry.capability)
        targets = [t for path in entry.targets for t in paths.read(path, call.arguments)]
        resolved.append(Resolved(call.step, call.name, cap.capability, cap.effect,
                                 tuple(dict.fromkeys(targets)), call.status, call))
    return tuple(resolved)
