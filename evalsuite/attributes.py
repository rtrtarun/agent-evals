"""Disk attributes stated in text (size, usage, state, environment), checked against the record."""
import re

from . import text

_SIZE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?(GB|TB)\b", re.I)
_OF = re.compile(r"(\d[\d,.]*)\s?(GB|TB)?\s+(?:used\s+)?(?:out\s+)?of\s+(?:its\s+)?(\d[\d,.]*)\s?(GB|TB)", re.I)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?%")
_STATE = re.compile(r"\b(not attached|unattached|attached)\b", re.I)
_ENV = re.compile(r"(?<!not )(?<!non-)(?<!non)\b(production|prod|development|dev|staging)\b", re.I)
_ENV_NAMES = {"prod": "production", "development": "dev"}
def _gb(value, unit):
    return text.number(value) * (1000 if unit.upper() == "TB" else 1)


def compare_attributes(disk, body):
    """Return (error messages, number of claims found)."""
    claims = []  # (label, stated, true, ok)

    def size(label, value, unit, true):
        stated = _gb(value, unit)
        slack = 0.01 * true if unit.upper() == "TB" else 0
        claims.append((label, f"{stated:g} GB", f"{true:g} GB", abs(stated - true) <= slack))

    for match in _OF.finditer(body):
        used, unit, total, total_unit = match.groups()
        size("used", used, unit or total_unit, disk.used_gb)
        size("size", total, total_unit, disk.size_gb)
    rest = _OF.sub(" ", body)
    for match in _SIZE.finditer(rest):
        before, after = rest[max(0, match.start() - 12):match.start()], rest[match.end():]
        if re.match(r"\s*(of\s+)?(free|unused|empty)", after, re.I):
            size("free", *match.groups(), disk.size_gb - disk.used_gb)
        elif re.match(r"\s*(of\s+)?(data\s+)?(used|in use)", after, re.I) or \
                re.search(r"\b(used?|uses|using)\W*$", before, re.I):
            size("used", *match.groups(), disk.used_gb)
        else:
            size("size", *match.groups(), disk.size_gb)
    for match in _PERCENT.finditer(body):
        if re.search(r"(under|below|less than|threshold\D*|<)\s*$",
                     body[max(0, match.start() - 15):match.start()], re.I):
            continue
        free = re.match(r"\s*(of\s+\w+\s+)?(free|unused|empty)", body[match.end():], re.I)
        true = 100 - disk.utilization if free else disk.utilization
        stated = float(match.group(1))
        claims.append(("unused %" if free else "utilization", f"{stated:g}%",
                       f"{true:g}%", abs(stated - true) <= 1))
    for match in _STATE.finditer(body):
        word = match.group(1).lower().replace("not attached", "unattached")
        claims.append(("state", word, disk.state, word == disk.state))
    for match in _ENV.finditer(body):
        word = _ENV_NAMES.get(match.group(1).lower(), match.group(1).lower())
        claims.append(("environment", word, disk.environment, word == disk.environment))
    errors = [f"{disk.disk_id} {label}: stated {stated}, actual {true}"
                  for label, stated, true, ok in claims if not ok]
    return errors, len(claims)
