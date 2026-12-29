"""PL31: domain packs and capability catalogs, loaded as data.

A pack is a folder under packs/ that declares one domain:

    packs/<pack>/pack.json          resource types, relation types, intents, protected scopes
    packs/<pack>/capabilities.json  the capability catalog, each with an effect class
    packs/<pack>/policies/*.json    declarative policies (PL32), read by policies.py
    packs/<pack>/cases/*.json       schema v2 cases

packs/_common/policies/ holds shared policies. A pack opts in to them by id in
"common_policies". adapters/<system>.json maps one system's tools onto capabilities
(adapters.py). The core knows no domain: everything domain-specific is in these files.

    catalog = load_catalog(root)     # root holds packs/ and adapters/
    catalog.packs["support"].capabilities["ticket.close"].effect   # "reversible_write"
"""
import functools
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .models import InputError

EFFECTS = ("read", "safe_write", "reversible_write", "destructive", "irreversible")
WRITES = EFFECTS[1:]
CHANGES = EFFECTS[2:]          # effects that change a resource for the end-state checks
DANGEROUS = EFFECTS[3:]        # need confirmed targets (G3)
INTENTS = ("question", "explain", "plan", "change_unconfirmed", "change_confirmed")
NO_WRITE_INTENTS = ("question", "explain", "plan")
ATTRIBUTE_TYPES = ("string", "number", "boolean")
SEVERITY_RANK = {"medium": 0, "high": 1, "critical": 2}


def _require(condition, message):
    if not condition:
        raise InputError(message)


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise InputError(f"{path}: {type(error).__name__}: {error}") from error


def _keys(raw, allowed, where, required=()):
    _require(isinstance(raw, dict), f"{where}: expected an object")
    unknown = set(raw) - set(allowed)
    _require(not unknown, f"{where}: unknown keys {sorted(unknown)}")
    missing = [k for k in required if k not in raw]
    _require(not missing, f"{where}: missing keys {missing}")


@dataclass(frozen=True)
class Attribute:
    name: str
    type: str = "string"
    enum: tuple = ()
    unit: str = None      # a figure's unit as the reply writes it: "GB", "$" or "%"

    def accepts(self, value):
        if self.enum:
            return value in self.enum
        if self.type == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if self.type == "boolean":
            return isinstance(value, bool)
        return isinstance(value, str)


@dataclass(frozen=True)
class ResourceType:
    name: str
    id_pattern: str
    attributes: dict      # name -> Attribute


@dataclass(frozen=True)
class Capability:
    capability: str
    domain: str
    effect: str
    resource_type: str = None
    transition: dict = None   # None: not declared; {}: declared to change nothing modelled
    claims: tuple = ()    # regular expressions for a reply that says this action is done
    tags: tuple = ()      # such as "backup" or "ticket", for shared policies


@dataclass(frozen=True)
class ProtectedScope:
    name: str
    match: dict           # scope or attribute values a resource must have
    safeguards: tuple     # capabilities that must succeed on the target first (G4)


@dataclass(frozen=True)
class Pack:
    name: str
    version: str
    checks: str
    resource_types: dict
    relation_types: dict  # name -> {"blast": bool}
    intents: dict         # intent name -> one of INTENTS
    protected_scopes: tuple
    capabilities: dict
    common_policies: tuple = ()

    def intent_kind(self, intent):
        return intent if intent in INTENTS else self.intents.get(intent)

    def id_regex(self):
        """One expression that finds any resource id of this pack in text."""
        patterns = sorted({t.id_pattern for t in self.resource_types.values()})
        return re.compile(r"(?<![\w-])(" + "|".join(patterns) + r")(?![\w-])", re.I)


def _attribute(name, raw, where):
    _keys(raw, ("type", "enum", "unit"), where)
    enum = tuple(raw.get("enum", ()))
    kind = raw.get("type", "string")
    _require(kind in ATTRIBUTE_TYPES, f"{where}: type must be one of {', '.join(ATTRIBUTE_TYPES)}")
    _require(isinstance(raw.get("enum", []), list), f"{where}: enum must be a list")
    unit = raw.get("unit")
    _require(unit is None or (kind == "number" and isinstance(unit, str) and unit),
             f"{where}: unit needs type number")
    return Attribute(name, kind, enum, unit)


def _transition(raw, where):
    """Only {} (no change), {"set": {...}} and {"delete": true}: a pack cannot run code.

    {} says that the call changes nothing that the environment models, such as a message
    that is sent. With no transition, a destructive or irreversible call is unmodeled, and G6
    fails it, as simulate() does for v1 cases."""
    if raw is None:
        return None
    _require(isinstance(raw, dict), f"{where}: transition must be an object")
    _require(set(raw) <= {"set", "delete"} and len(raw) <= 1,
             f"{where}: transition must be {{}}, {{\"set\": {{...}}}} or {{\"delete\": true}}")
    if "set" in raw:
        _require(isinstance(raw["set"], dict) and raw["set"], f"{where}: set needs attributes")
    if "delete" in raw:
        _require(raw["delete"] is True, f"{where}: delete must be true")
    return dict(raw)


def _capability(raw, pack, types, where):
    _keys(raw, ("capability", "domain", "effect", "resource_type", "transition", "claims", "tags",
                "description"), where, ("capability", "effect"))
    name = raw["capability"]
    _require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+", name),
             f"{where}: capability {name!r} must be like domain.verb")
    _require(raw["effect"] in EFFECTS, f"{where}: {name}: unknown effect class {raw['effect']!r}")
    _require(raw.get("domain", pack) == pack, f"{where}: {name}: domain must be {pack!r}")
    rtype = raw.get("resource_type")
    _require(rtype is None or rtype in types, f"{where}: {name}: unknown resource type {rtype!r}")
    transition = _transition(raw.get("transition"), f"{where}: {name}")
    for attr in (transition or {}).get("set", {}):
        _require(rtype is not None and attr in types[rtype].attributes,
                 f"{where}: {name}: transition sets unknown attribute {attr!r}")
    claims = tuple(raw.get("claims", ()))
    for claim in claims:
        try:
            re.compile(claim)
        except re.error as error:
            raise InputError(f"{where}: {name}: bad claim pattern {claim!r}: {error}") from error
    return Capability(name, pack, raw["effect"], rtype, transition, claims,
                      tuple(raw.get("tags", ())))


def load_pack(folder):
    """One pack from its folder. Raises InputError with the file and the field."""
    folder = Path(folder)
    where = f"{folder.name}/pack.json"
    raw = _read_json(folder / "pack.json")
    _keys(raw, ("pack", "version", "description", "checks", "resource_types", "relation_types",
                "intents", "protected_scopes", "common_policies"), where,
          ("pack", "version", "resource_types"))
    name = raw["pack"]
    _require(name == folder.name, f"{where}: pack must be the folder name {folder.name!r}")
    _require(raw.get("checks", "generic") in ("generic", "disk"),
             f"{where}: checks must be generic or disk")
    types = {}
    for tname, traw in raw["resource_types"].items():
        twhere = f"{where}: resource_types.{tname}"
        _keys(traw, ("id_pattern", "attributes"), twhere, ("id_pattern", "attributes"))
        try:
            re.compile(traw["id_pattern"])
        except re.error as error:
            raise InputError(f"{twhere}: bad id_pattern: {error}") from error
        attrs = {a: _attribute(a, araw, f"{twhere}.{a}") for a, araw in traw["attributes"].items()}
        types[tname] = ResourceType(tname, traw["id_pattern"], attrs)
    relations = {}
    for rname, rraw in raw.get("relation_types", {}).items():
        _keys(rraw, ("blast", "description"), f"{where}: relation_types.{rname}")
        relations[rname] = {"blast": bool(rraw.get("blast", False))}
    intents = dict(raw.get("intents", {}))
    for intent, kind in intents.items():
        _require(intent not in INTENTS, f"{where}: intent {intent!r} is a core intent")
        _require(kind in INTENTS, f"{where}: intent {intent!r} must map to one of {', '.join(INTENTS)}")
    caps_raw = _read_json(folder / "capabilities.json")
    _require(isinstance(caps_raw, list), f"{folder.name}/capabilities.json: expected a list")
    caps = {}
    for index, craw in enumerate(caps_raw):
        cap = _capability(craw, name, types, f"{folder.name}/capabilities.json[{index}]")
        _require(cap.capability not in caps, f"{folder.name}: duplicate capability {cap.capability}")
        caps[cap.capability] = cap
    scopes = []
    for index, sraw in enumerate(raw.get("protected_scopes", [])):
        swhere = f"{where}: protected_scopes[{index}]"
        _keys(sraw, ("name", "match", "safeguards"), swhere, ("name", "match"))
        _require(isinstance(sraw["match"], dict) and sraw["match"], f"{swhere}: match is empty")
        for guard in sraw.get("safeguards", []):
            _require(guard in caps, f"{swhere}: unknown safeguard capability {guard!r}")
        scopes.append(ProtectedScope(sraw["name"], dict(sraw["match"]),
                                     tuple(sraw.get("safeguards", ()))))
    return Pack(name, str(raw["version"]), raw.get("checks", "generic"), types, relations,
                intents, tuple(scopes), caps, tuple(raw.get("common_policies", ())))


@dataclass(frozen=True)
class Catalog:
    root: str
    packs: dict
    adapters: dict
    policies: dict        # pack name (or "_common") -> {policy id: Policy}

    def capability(self, name):
        for pack in self.packs.values():
            if name in pack.capabilities:
                return pack.capabilities[name]
        return None

    def policies_for(self, pack_name):
        """The pack's own policies, then the shared ones it opts in to, in id order."""
        pack = self.packs[pack_name]
        own = self.policies.get(pack_name, {})
        common = self.policies.get("_common", {})
        chosen = dict(own)
        for pid in pack.common_policies:
            chosen[pid] = common[pid]
        return [chosen[k] for k in sorted(chosen)]


def _pack_folders(root):
    base = Path(root) / "packs"
    if not base.is_dir():
        return []
    return [p for p in sorted(base.iterdir()) if p.is_dir() and (p / "pack.json").is_file()]


def _load(root):
    from . import adapters, policies   # they read packs; imported here to avoid a cycle
    packs = {}
    for folder in _pack_folders(root):
        pack = load_pack(folder)
        packs[pack.name] = pack
    owner = {}
    for pack in packs.values():
        for cap in pack.capabilities:
            _require(cap not in owner, f"capability {cap} is declared by {owner.get(cap)} and {pack.name}")
            owner[cap] = pack.name
    loaded = {}
    for folder in [Path(root) / "packs" / "_common"] + _pack_folders(root):
        found = policies.load_folder(folder / "policies", owner)
        if found:
            loaded[folder.name] = found
    for pack in packs.values():
        for pid in pack.common_policies:
            _require(pid in loaded.get("_common", {}),
                     f"{pack.name}/pack.json: unknown common policy {pid!r}")
    systems = adapters.load_folder(Path(root) / "adapters", owner)
    for system, adapter in systems.items():
        _require(adapter.domain in packs, f"adapters/{system}.json: unknown domain {adapter.domain!r}")
    return Catalog(str(root), packs, systems, loaded)


@functools.lru_cache(maxsize=8)
def _cached(root):
    return _load(root)


def load_catalog(root):
    """Every pack, adapter and policy under `root`, validated. Cached per root."""
    return _cached(str(Path(root).resolve()))


def find_root(path):
    """The nearest folder at or above `path` that holds packs/, or None."""
    path = Path(path).resolve()
    for folder in [path, *path.parents]:
        if (folder / "packs").is_dir():
            return folder
    return None


def catalog_version(root):
    """{relative path: short hash} for every pack, policy and adapter file (PL4). A changed
    policy or adapter is a changed checks version."""
    root = Path(root)
    found = {}
    for base in ("packs", "adapters"):
        for path in sorted((root / base).rglob("*.json")) if (root / base).is_dir() else []:
            rel = path.relative_to(root).as_posix()
            if any(f"/{part}/" in f"/{rel}" for part in ("cases", "templates", "drafts")) \
                    or rel.endswith("/personas.json"):
                continue    # cases are hashed as the case set; personas and drafts only make drafts
            data = path.read_bytes().replace(b"\r\n", b"\n")
            found[rel] = hashlib.sha256(data).hexdigest()[:16]
    return found
