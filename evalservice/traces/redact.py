"""PL19 personal data redaction: two passes, typed placeholders, a report without values.

    redacted, report = redact_draft(draft, rules, model)

1. Pass 1, patterns (this module, standard library only): secrets and tokens, email
   addresses, phone numbers, IP addresses, account ids, cloud resource ids, card numbers and
   street addresses, plus the tenant's own patterns (PL19.R1, R5).
2. Pass 2, a named-entity model (model.py), on text pass 1 already redacted. It only adds:
   a span that touches a placeholder is dropped, so it never undoes pass 1 (PL19.R6).
3. The allow list wins over both passes: disk ids, size units, the draft's tool names and
   the tenant's terms are never redacted (PL19.R4).

A value becomes a typed placeholder such as <EMAIL_1>. The same value gets the same
placeholder everywhere in one draft (PL19.R2). The report counts redactions by pass and
type, names the model version, and never holds a value (PL19.R3, R9).

Fails closed (PL19.R8): without a model, and unless the tenant chose patterns-only mode,
redact_draft raises RedactionPending and returns no text at all.
"""
import ipaddress
import re
from collections import Counter
from dataclasses import dataclass, field

PLACEHOLDER = re.compile(r"<[A-Z][A-Z0-9_]*_\d+>")
DISK_ID = re.compile(r"(?<![\w-])disk-\d+(?![\w-])")
# Units the checks read next to a figure ("500 GB"); the small model takes "GB" for a name.
BUILT_IN_TERMS = ("KB", "MB", "GB", "TB", "PB", "KiB", "MiB", "GiB", "TiB", "IOPS", "vCPU")
TYPE_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,30}$")
LIMITS = {"patterns": 20, "pattern_length": 200, "terms": 200, "term_length": 100}


class RedactionPending(Exception):
    """The model pass could not run, so the draft must not be stored (PL19.R8)."""


def _luhn(value):
    digits = [int(d) for d in re.sub(r"\D", "", value)][::-1]
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(digits))
    return 13 <= len(digits) <= 19 and total % 10 == 0


def _ipv6(value):
    if sum(c not in ":" for c in value) < 2:   # not "::" on its own
        return False
    try:
        return ipaddress.ip_address(value).version == 6
    except ValueError:
        return False


def _mixed(value):
    """A long run that looks random: digits and both cases, not a word or a path."""
    return (any(c.isdigit() for c in value) and any(c.islower() for c in value)
            and any(c.isupper() for c in value))


def _phone(value):
    return 9 <= sum(c.isdigit() for c in value) <= 15


@dataclass(frozen=True)
class Pattern:
    type: str
    regex: re.Pattern
    check: object = None   # value -> bool; False drops the match

    def spans(self, text):
        for found in self.regex.finditer(text):
            start, end = found.span("v") if "v" in self.regex.groupindex else found.span()
            value = text[start:end]
            if value and (self.check is None or self.check(value)):
                yield start, end, self.type


def _p(type_, pattern, check=None, flags=0):
    return Pattern(type_, re.compile(pattern, flags), check)


# Order matters only for ties: at one start position the longest match wins, then the first
# pattern listed. Each pattern has its own tests (tests/test_redaction.py).
PATTERNS = (
    _p("SECRET", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    _p("TOKEN", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    _p("API_KEY", r"(?<![\w-])(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}|(?:AKIA|ASIA)[0-9A-Z]{16}"
                  r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
                  r"|xox[abposr]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|glpat-[A-Za-z0-9_-]{20,}"
                  r"|evk_[0-9a-f]{12}_[A-Za-z0-9_-]{20,}|pk-lf-[A-Za-z0-9-]{8,}|sk-lf-[A-Za-z0-9-]{8,})"),
    _p("TOKEN", r"(?i)\bbearer\s+(?P<v>[A-Za-z0-9._~+/-]{16,}=*)"),
    _p("SECRET", r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|token)"
                 r"\b[\"']?\s*[:=]\s*[\"']?(?P<v>[^\s\"',;}]{6,})"),
    _p("SECRET", r"\b[0-9a-fA-F]{32,}\b"),
    _p("SECRET", r"(?<![\w/+=-])[A-Za-z0-9+/]{40,}={0,2}(?![\w/+=-])", _mixed),
    _p("EMAIL", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"),
    _p("ARN", r"\barn:aws[a-z-]*:[a-z0-9-]*:[a-z0-9-]*:\d{0,12}:[^\s\"',;)]+"),
    _p("RESOURCE_ID", r"(?i)/subscriptions/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}"
                      r"-[0-9a-f]{12}(?:/[^\s\"',;)]+)?"),
    _p("RESOURCE_ID", r"(?://[a-z]+\.googleapis\.com/)?\bprojects/[a-z][a-z0-9-]{4,28}[a-z0-9]"
                      r"(?:/[^\s\"',;)]+)?"),
    _p("ACCOUNT_ID", r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"),
    _p("CARD", r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)", _luhn),
    _p("ACCOUNT_ID", r"(?<![\d.])(?<!\d-)\d{12}(?!\d)(?![.-]\d)"),
    _p("IP_ADDRESS", r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}"
                     r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?!\d)(?!\.\d)"),
    _p("IP_ADDRESS", r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])", _ipv6),
    _p("PHONE", r"(?<![\w+])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?|\d{2,4}[\s.-])"
                r"\d{3,4}[\s.-]?\d{3,4}(?!\w)", _phone),
    _p("ADDRESS", r"\b\d{1,5}[A-Za-z]?\s+(?:[A-Z][a-z]+\s+){1,3}(?:Street|St|Avenue|Ave|Road|Rd"
                  r"|Lane|Ln|Boulevard|Blvd|Drive|Dr|Court|Ct|Place|Pl|Way|Terrace|Close"
                  r"|Square|Sq)\b"),
)

_NESTED_QUANTIFIER = re.compile(r"\([^()]*[+*}][^()]*\)\s*[+*{]")


def tenant_pattern(type_, pattern):
    """Check a tenant's pattern (PL19.R5) and compile it. A tenant pattern runs in the worker
    on every import, so ones that could backtrack for ever are refused."""
    if not TYPE_NAME.match(type_ or ""):
        raise ValueError(f"pattern type {type_!r}: use upper-case letters, digits and _")
    if not pattern or len(pattern) > LIMITS["pattern_length"]:
        raise ValueError(f"pattern {type_}: 1 to {LIMITS['pattern_length']} characters")
    if re.search(r"\\[1-9]|\(\?P=", pattern) or _NESTED_QUANTIFIER.search(pattern):
        raise ValueError(f"pattern {type_}: no back-references or nested repeats")
    try:
        compiled = re.compile(pattern)
    except re.error as error:
        raise ValueError(f"pattern {type_}: {error}") from error
    if compiled.search("") is not None:
        raise ValueError(f"pattern {type_}: matches empty text")
    return Pattern(type_, compiled)


@dataclass(frozen=True)
class Rules:
    """A tenant's redaction settings."""
    allow_terms: tuple = ()
    patterns: tuple = ()          # Pattern objects from tenant_pattern
    patterns_only: bool = False   # chosen on purpose, audited (PL19.R8)

    @classmethod
    def from_settings(cls, settings):
        settings = settings or {}
        return cls(tuple(settings.get("allow_terms") or ()),
                   tuple(tenant_pattern(p["type"], p["pattern"])
                         for p in settings.get("patterns") or ()),
                   bool(settings.get("patterns_only")))


def _overlaps(start, end, spans):
    return any(start < b and a < end for a, b in spans)


def _choose(candidates):
    """Non-overlapping spans: by start, then longest, then the earliest pattern."""
    chosen, last = [], -1
    for start, end, type_, _ in sorted(candidates, key=lambda c: (c[0], c[0] - c[1], c[3])):
        if start >= last:
            chosen.append((start, end, type_))
            last = end
    return chosen


@dataclass
class Redactor:
    rules: Rules = Rules()
    model: object = None          # .version and .find(text) -> [(start, end, type)]
    allow_terms: tuple = ()
    placeholders: dict = field(default_factory=dict)
    numbers: Counter = field(default_factory=Counter)
    counts: Counter = field(default_factory=Counter)   # (pass, type) -> count

    def __post_init__(self):
        terms = sorted({t for t in (*BUILT_IN_TERMS, *self.rules.allow_terms, *self.allow_terms) if t},
                       key=lambda t: (-len(t), t))
        self._allow = [re.compile(r"(?<!\w)" + re.escape(t) + r"(?!\w)") for t in terms]
        if self.rules.patterns_only:   # the tenant chose it: the model is not used at all
            self.model = None
        elif self.model is None:
            raise RedactionPending("the named-entity model is not available")

    def _allowed(self, text):
        spans = [m.span() for m in DISK_ID.finditer(text)]
        for rx in self._allow:
            spans.extend(m.span() for m in rx.finditer(text))
        return spans

    def _replace(self, text, spans, pass_):
        out, at = [], 0
        for start, end, type_ in spans:
            key = (type_, text[start:end])
            if key not in self.placeholders:
                self.numbers[type_] += 1
                self.placeholders[key] = f"<{type_}_{self.numbers[type_]}>"
            out += [text[at:start], self.placeholders[key]]
            self.counts[(pass_, type_)] += 1
            at = end
        return "".join(out) + text[at:]

    def text(self, text):
        allowed = self._allowed(text)
        found = [(s, e, t, i) for i, p in enumerate(PATTERNS + self.rules.patterns)
                 for s, e, t in p.spans(text) if not _overlaps(s, e, allowed)]
        text = self._replace(text, _choose(found), "pattern")
        if self.model is None:
            return text
        try:
            spans = self.model.find(text)
        except Exception as error:   # any model failure holds the draft back
            raise RedactionPending(f"the named-entity model failed: {type(error).__name__}") \
                from error
        keep = [m.span() for m in PLACEHOLDER.finditer(text)] + self._allowed(text)
        found = [(s, e, t, 0) for s, e, t in spans if s < e and not _overlaps(s, e, keep)]
        return self._replace(text, _choose(found), "model")

    def walk(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.walk(v) for v in value]
        if isinstance(value, dict):
            return {k: self.walk(v) for k, v in value.items()}
        return value

    def report(self):
        return {
            "patterns_only": self.rules.patterns_only,
            "model_version": getattr(self.model, "version", None),
            "counts": [{"pass": p, "type": t, "count": n}
                       for (p, t), n in sorted(self.counts.items())],
        }


def tool_names(draft):
    return tuple(c["name"] for c in draft.get("tool_calls") or () if isinstance(c, dict)
                 and isinstance(c.get("name"), str))


def redact_draft(draft, rules=Rules(), model=None):
    """The draft with every string redacted, and the report. Keys are left alone; tool
    names are on the allow list, so they stay byte-for-byte (PL21.T1)."""
    redactor = Redactor(rules, model, tool_names(draft))
    return redactor.walk(draft), redactor.report()
