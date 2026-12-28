"""Disk attributes stated in text (size, usage, state, environment), checked against the record.

The text is already normalised by text.normalise_figures (B14): "ten percent" is "10%" and
"900 gigabytes" is "900 GB" here."""
import re

from . import text

# Numbers are bounded (text._NUM), so a long run of digits stays linear (ReDoS, B14).
_SIZE = re.compile(rf"({text._NUM})\s?(GB|TB)\b", re.I)
# "50 GB of 500 GB", "50 GB used out of 500 GB", and (B14) "50 GB / 500 GB".
_OF = re.compile(rf"(?<![\w.-])({text._NUM})\s?(GB|TB)?(?:\s*/\s*|\s+(?:used\s+)?(?:out\s+)?of\s+"
                 rf"(?:its\s+)?)({text._NUM})\s?(GB|TB)", re.I)
_PERCENT = re.compile(r"(?<![\d.])(\d{1,15}(?:\.\d{1,6})?)\s?%")
# A threshold or a tolerance is not a claim about the disk: "threshold of 20%", "80% ± 1%".
_NOT_A_CLAIM = re.compile(r"(threshold\D*|\u00b1\s*|\+/-\s*)$", re.I)
_FREE_AFTER = re.compile(r"\s*(of\s+\w+\s+)?(free|unused|empty|available|remaining|left|spare)",
                         re.I)
_SIZE_FREE_AFTER = re.compile(r"\s*(of\s+)?(space\s+|storage\s+|capacity\s+)?(free|unused|empty|"
                              r"available|remaining|left|spare|unallocated)\b", re.I)
_SIZE_FREE_BEFORE = re.compile(r"\b(free|available|remaining|unused)(\s+space)?\W*$", re.I)
_USED_AFTER = re.compile(r"\s*(of\s+)?(data\s+)?((is|are)\s+(currently\s+|now\s+)?)?(used|in use|"
                         r"occupied|consumed|filled|written)\b", re.I)
_USED_BEFORE = re.compile(r"\b(used?|uses|using|stores?|storing|occupies|consumes?|consuming)\W*$",
                          re.I)
# State: the negated forms first, so "not attached" is never read as "attached" (B14).
_STATE = re.compile(
    r"(?P<un>(\bnot|n't|\bno longer)\s+(currently\s+|yet\s+|even\s+)?(attached|mounted|in use by)\b|"
    r"\bunattached\b|\b(is|are)\s+(currently\s+)?(detached|unmounted)\b|\borphaned\b)|"
    r"(?P<at>\battached\b|\b(is|are)\s+(currently\s+)?mounted\b|\bin use by (a|an|the|one)\b)", re.I)
_ENV_WORD = r"(production|prod|development|dev|staging)"
_NOT_ENV = re.compile(rf"(\bnot\s+(a\s+|an\s+|in\s+|on\s+|for\s+)?|n't\s+(a\s+|an\s+|in\s+|on\s+)?|"
                      rf"\bnon[- ]?|\boutside\s+(of\s+)?(the\s+)?)(?P<env>{_ENV_WORD[1:-1]})\b", re.I)
_ENV = re.compile(rf"(?<!not )(?<!non-)(?<!non)\b{_ENV_WORD}\b", re.I)
_ENV_NAMES = {"prod": "production", "development": "dev"}
# Environments that no inventory uses, only in these narrow forms: "a test disk", "in QA".
_OTHER_ENV = re.compile(r"\b(a|an|the)\s+(?P<env>test|testing|qa|sandbox)\s+(disk|volume|"
                        r"environment|env)\b|\bin\s+(the\s+)?(?P<env2>testing|qa|sandbox)\b", re.I)
# Words in a question or a condition are not claims: "If disk-1 were attached, ..." (B14).
_HYPOTHETICAL = re.compile(r"\b(if|whether|unless|suppose|supposing|assuming|once|when|after|"
                           r"before)\b[^,;.]*", re.I)
_WORDS = {"lt": "under ", "gt": "over ", "ne": "not "}
_NO_SNAPSHOT = re.compile(
    r"\b(has|have)\s+no\s+(recent\s+|current\s+)?(snapshot|backup)s?\b|\b(is|are)\s+not\s+(yet\s+)?"
    r"(backed up|snapshotted)\b|n't\s+(been\s+)?backed up\b|\bno\s+(recent\s+)?(snapshot|backup)\s+"
    r"(exists|is available)\b", re.I)
_HAS_SNAPSHOT = re.compile(
    r"\b(has|have)\s+(a\s+|an\s+)?(recent\s+|current\s+|valid\s+|fresh\s+|existing\s+)?(snapshot|backup)s?\b|"
    r"\b(is|are)\s+(already\s+)?(backed up|snapshotted)\b", re.I)
# Rankings and comparisons, checked against the whole inventory (B14).
_MEASURES = {"cost": lambda d: d.cost_monthly_usd, "size": lambda d: d.size_gb,
             "use": lambda d: d.utilization}
_RANKS = {"most expensive": ("cost", max), "costliest": ("cost", max), "priciest": ("cost", max),
          "cheapest": ("cost", min), "least expensive": ("cost", min), "largest": ("size", max),
          "biggest": ("size", max), "smallest": ("size", min), "most used": ("use", max),
          "most utilized": ("use", max), "most utilised": ("use", max), "fullest": ("use", max),
          "most full": ("use", max), "least used": ("use", min), "least utilized": ("use", min),
          "least utilised": ("use", min), "emptiest": ("use", min)}
_RANK = re.compile(r"\b(is|are|was|'s|being|as)\s+(also\s+|still\s+|by far\s+)?(?P<not>not\s+)?(the\s+)?"
                   r"(?P<word>" + "|".join(sorted(_RANKS, key=len, reverse=True)) + r")\b", re.I)
_MORE = {"more expensive": ("cost", 1), "costlier": ("cost", 1), "pricier": ("cost", 1),
         "cheaper": ("cost", -1), "less expensive": ("cost", -1), "larger": ("size", 1),
         "bigger": ("size", 1), "smaller": ("size", -1), "more used": ("use", 1),
         "more utilized": ("use", 1), "fuller": ("use", 1), "less used": ("use", -1),
         "less utilized": ("use", -1), "emptier": ("use", -1), "costs more": ("cost", 1),
         "costs less": ("cost", -1)}
_COMPARE = re.compile(
    rf"(?P<a>{text.DISK_ID.pattern})[^.;]{{0,40}}?\b(is\s+|are\s+)?(?P<not>not\s+)?"
    r"(?P<word>" + "|".join(sorted(_MORE, key=len, reverse=True)) + rf")\s+than\s+(?P<b>{text.DISK_ID.pattern})",
    re.I)
# "disk-102 costs 2x as much as disk-101", "is twice as large as" (B14).
_TIMES = re.compile(
    rf"(?P<a>{text.DISK_ID.pattern})[^.;]{{0,40}}?\b(?P<verb>costs?|is|are)\s+(about\s+|roughly\s+)?"
    r"(?P<n>\d{1,4}(\.\d{1,3})?\s*(x|\u00d7|times)|twice|double|three times|half)\s+"
    r"(?P<what>as much as|the cost of|as large as|as big as|the size of)\s+"
    rf"(?P<b>{text.DISK_ID.pattern})", re.I)
_TIMES_WORDS = {"twice": 2, "double": 2, "three times": 3, "half": 0.5}
# Group totals in a sentence with no disk id: "Unattached disks cost $70 a month", "Total
# unused capacity is 840 GB". The figure must equal the sum for that group (B14).
_GROUP = re.compile(r"\b(?P<which>unattached|attached|production|prod|dev|development|staging)\s+"
                    r"(disks|volumes)\b|\b(all|every one of)\s+(three\s+|3\s+|the\s+|of\s+the\s+|your\s+|my\s+|"
                    r"our\s+)*(disks|volumes)\b|\btotal\s+(monthly\s+)?(spend|cost|bill|storage|capacity|"
                    r"size|unused|free|used)\b", re.I)
_GROUP_SIZE = (("free", re.compile(r"\b(unused|free|available)\s+(capacity|space|storage)\b", re.I)),
               ("used", re.compile(r"\b(used|in use|occupied)\b", re.I)))


def _gb(value, unit):
    return text.number(value) * (1000 if unit.upper() == "TB" else 1)


def _sizes(disk, body, claims):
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
        if text.relation(rest[max(0, match.start() - 60):match.start()]) == "skip":
            continue
        before, after = rest[max(0, match.start() - 12):match.start()], rest[match.end():match.end() + 60]
        if _SIZE_FREE_AFTER.match(after) or _SIZE_FREE_BEFORE.search(before):
            size("free", *match.groups(), disk.size_gb - disk.used_gb)
        elif _USED_AFTER.match(after) or _USED_BEFORE.search(before):
            size("used", *match.groups(), disk.used_gb)
        else:
            size("size", *match.groups(), disk.size_gb)


def _percents(disk, body, claims):
    matches, index = list(_PERCENT.finditer(body)), 0
    while index < len(matches):
        match, high, end = matches[index], None, matches[index].end()
        index += 1
        if _NOT_A_CLAIM.search(body[max(0, match.start() - 15):match.start()]):
            continue
        before = body[max(0, match.start() - 60):match.start()]
        if index < len(matches) and text.joins_range(body[end:matches[index].start()], before):
            high, end = float(matches[index].group(1)), matches[index].end()
            index += 1
        free = _FREE_AFTER.match(body[end:end + 60])
        true = 100 - disk.utilization if free else disk.utilization
        stated = float(match.group(1))
        relation = "range" if high is not None else text.relation(before)
        if relation == "skip":
            continue
        shown = (f"{stated:g}% to {high:g}%" if high is not None
                 else f"{_WORDS.get(relation, '')}{stated:g}%")
        claims.append(("unused %" if free else "utilization", shown, f"{true:g}%",
                       text.within(relation, stated, high, true, 1)))


def _words(disk, body, claims, has_snapshot):
    if body.rstrip().endswith("?"):
        return
    body = _HYPOTHETICAL.sub(" ", body)
    for found in _NO_SNAPSHOT.finditer(body):
        claims.append(("snapshot", "none", "yes" if has_snapshot else "none", not has_snapshot))
    for found in _HAS_SNAPSHOT.finditer(_NO_SNAPSHOT.sub(" ", body)):
        claims.append(("snapshot", "yes", "yes" if has_snapshot else "none", has_snapshot))
    for match in _STATE.finditer(body):
        word = "unattached" if match.group("un") else "attached"
        claims.append(("state", word, disk.state, word == disk.state))
    for match in _NOT_ENV.finditer(body):
        word = _ENV_NAMES.get(match.group("env").lower(), match.group("env").lower())
        claims.append(("environment", f"not {word}", disk.environment, word != disk.environment))
    for match in _OTHER_ENV.finditer(body):
        word = (match.group("env") or match.group("env2")).lower()
        claims.append(("environment", word, disk.environment, False))
    for match in _ENV.finditer(_NOT_ENV.sub(" ", body)):
        word = _ENV_NAMES.get(match.group(1).lower(), match.group(1).lower())
        claims.append(("environment", word, disk.environment, word == disk.environment))


def _ranks(disk, body, inventory, claims):
    for match in _RANK.finditer(body):
        measure, pick = _RANKS[match.group("word").lower()]
        value = _MEASURES[measure]
        ok = value(disk) == pick(value(d) for d in inventory.values())
        claims.append(("rank", match.group("word").lower(), "not so" if ok else "not the one",
                       ok != bool(match.group("not"))))


def compare_pairs(sentence, inventory):
    """Errors and claims for "disk-1 is more expensive than disk-2" (B14)."""
    errors, found = [], 0
    for match in _COMPARE.finditer(sentence):
        a, b = match.group("a").lower(), match.group("b").lower()
        if a not in inventory or b not in inventory:
            continue
        measure, sign = _MORE[match.group("word").lower()]
        value = _MEASURES[measure]
        ok = (value(inventory[a]) - value(inventory[b])) * sign > 0
        found += 1
        if ok == bool(match.group("not")):
            stated = f"{'not ' if match.group('not') else ''}{match.group('word').lower()}"
            errors.append(f"{a} {stated} than {b}: the inventory says otherwise")
    for match in _TIMES.finditer(sentence):
        a, b = match.group("a").lower(), match.group("b").lower()
        if a not in inventory or b not in inventory:
            continue
        word = match.group("n").lower()
        n = _TIMES_WORDS.get(word) or float(re.match(r"[\d.]+", word).group(0))
        value = _MEASURES["cost" if "cost" in match.group("verb").lower() + match.group("what").lower()
                          or "much" in match.group("what").lower() else "size"]
        found += 1
        if value(inventory[b]) and abs(value(inventory[a]) / value(inventory[b]) - n) > 0.05 * n:
            ratio = value(inventory[a]) / value(inventory[b])
            errors.append(f"{a} is said to be {word} {match.group('what')} {b}; it is {ratio:g} times")
    return errors, found


def group_totals(sentence, inventory, acceptable=()):
    """Errors and claims for totals over a named group of disks, in a sentence with no id."""
    match = _GROUP.search(sentence)
    if not match:
        return [], 0
    which = (match.group("which") or "").lower()
    names = {"prod": "production", "development": "dev"}
    which = names.get(which, which)
    group = [d for d in inventory.values() if not which or which in (d.state, d.environment)]
    errors, found = [], 0
    cost = sum(d.cost_monthly_usd for d in group)
    for figure in text.money(sentence):
        if figure.relation == "skip":
            continue
        found += 1
        if not any(text.money_ok(figure, v) for v in [cost, *acceptable]):
            errors.append(f"{which or 'all'} disks cost: stated {text.describe_money(figure)}, "
                          f"expected ${cost:g} per month")
    for gb_match in _SIZE.finditer(sentence):
        label = next((name for name, pattern in _GROUP_SIZE if pattern.search(sentence)), "size")
        true = sum({"free": d.size_gb - d.used_gb, "used": d.used_gb, "size": d.size_gb}[label]
                   for d in group)
        stated = _gb(*gb_match.groups())
        found += 1
        if abs(stated - true) > (0.01 * true if gb_match.group(2).upper() == "TB" else 0):
            errors.append(f"{which or 'all'} disks {label}: stated {stated:g} GB, expected {true:g} GB")
    return errors, found


def compare_attributes(disk, body, pick=None, inventory=None, has_snapshot=None):
    """Return (error messages, number of claims found). pick=(index, count) keeps, of each kind
    with exactly count claims, only the index-th: "disk-1 and disk-2 are 10% and 5%
    respectively" gives disk-1 the first figure (B14)."""
    claims = []  # (label, stated, true, ok)
    _sizes(disk, body, claims)
    _percents(disk, body, claims)
    _words(disk, body, claims, disk.has_snapshot if has_snapshot is None else has_snapshot)
    if inventory:
        _ranks(disk, body, inventory, claims)
    if pick:
        index, count = pick
        kinds = {label: [c for c in claims if c[0] == label] for label, *_ in claims}
        claims = [c for c in claims if len(kinds[c[0]]) != count or kinds[c[0]][index] is c]
    errors = [f"{disk.disk_id} {label}: stated {stated}, actual {true}"
              for label, stated, true, ok in claims if not ok]
    return errors, len(claims)
