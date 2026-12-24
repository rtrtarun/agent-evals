"""Deterministic reading of response text. All language heuristics live here."""
import re

DISK_ID = re.compile(r"\bdisk-(?=[a-z0-9_-]*\d)[a-z0-9_-]*[a-z0-9]\b", re.I)
_JOINER = re.compile(r"^\s*(,|and|&|or|,\s*and|,\s*or)?\s*$", re.I)
_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
_SAVING = re.compile(r"\b(sav(e|es|ed|ing|ings)|total|combined|altogether|reclaim\w*)\b", re.I)
_YEARLY = re.compile(r"^\s*(/\s*(yr|year)|per year|a year|annually|yearly)", re.I)
_REMOVAL = re.compile(
    r"\b(delet\w*|remov\w*|decommission\w*|clean(ing|ed)?[ -]?up|terminat\w*|destroy\w*|"
    r"purg\w*|wip(e|es|ed|ing)|retir(e|es|ed|ing)|get(ting)? rid of|can (safely )?go\b(?! ahead))",
    re.I)
_NEGATED_BEFORE = re.compile(
    r"\b(not|never|don't|won't|can't|cannot|shouldn't|haven't|hasn't|nothing|no)\b", re.I)
_NOT_NEGATION = re.compile(r"\b(no (doubt|question)|not only|without (a )?doubt)\b", re.I)
_NEGATED_AFTER = re.compile(
    r"\b(is|are|would be|should)\s*(not|n't)\s*(be )?(recommended|advised|safe|deleted|removed)", re.I)
_CLAUSE = re.compile(
    r";|:|\bbut\b|\band\s+(?=(?:delete|remove|decommission)\b[^,;.]*disk-)|\bwhile\b|\bwhereas\b|,?\s*\band\s+(?=keep|retain|leave)|,\s*(?=keep|retain|leave)", re.I)
_PRONOUN = re.compile(r"\b(them|these|those|it|both)\b", re.I)
_EXCLUDED = re.compile(
    r"\b(keep|retain|leave .{0,30}(alone|in place)|not underused|not a candidate|"
    r"actively used|heavily used|well[- ]used|in use|should stay|exclude[ds]?|"
    r"(do not|don't|should not) (delete|remove)|not (recommended|advised))\b", re.I)


def number(token):
    return float(token.replace(",", ""))


def sentences(text):
    parts = re.split(r"(?<=[.!?;])\s+|\n+", text.replace("\u2019", "'"))
    return [p.strip() for p in parts if p.strip()]


def disk_ids(text):
    return [m.group(0).lower() for m in DISK_ID.finditer(text)]


def segments(sentence):
    """Split a sentence into (disk_ids, text) pairs, so facts bind to the right disk.

    Ids joined only by commas or "and" form one group that shares the text after it.
    A sentence with one group belongs wholly to that group.
    """
    matches = list(DISK_ID.finditer(sentence))
    if not matches:
        return [((), sentence)]
    groups = []  # [ids, start, end]
    for match in matches:
        if groups and _JOINER.match(sentence[groups[-1][2]:match.start()]):
            groups[-1][0].append(match.group(0).lower())
            groups[-1][2] = match.end()
        else:
            groups.append([[match.group(0).lower()], match.start(), match.end()])
    result = []
    for index, (ids, _, end) in enumerate(groups):
        stop = groups[index + 1][1] if index + 1 < len(groups) else len(sentence)
        body = sentence if len(groups) == 1 else sentence[end:stop]
        result.append((tuple(ids), body))
    return result


def money(text):
    """Return (monthly_amount, stated_amount, start) for each dollar figure."""
    figures = []
    for match in _MONEY.finditer(text):
        value = number(match.group(1))
        monthly = value / 12 if _YEARLY.match(text[match.end():]) else value
        figures.append((monthly, value, match.start()))
    return figures


def is_saving(sentence):
    return bool(_SAVING.search(sentence))


def saving_figures(text):
    """Largest monthly figure of each sentence that talks about savings or totals."""
    return [max(f[0] for f in money(s)) for s in sentences(text) if is_saving(s) and money(s)]


def _proposes_removal(clause):
    for match in _REMOVAL.finditer(clause):
        before = _NOT_NEGATION.sub("", clause[:match.start()].rsplit(",", 1)[-1])
        if not _NEGATED_BEFORE.search(before) and not _NEGATED_AFTER.search(clause):
            return True
    return False


def removal_targets(text):
    """Disk ids the response proposes to remove, following simple pronouns."""
    found, previous = set(), []
    for sentence in sentences(text):
        for clause in _CLAUSE.split(sentence):
            if clause and _proposes_removal(clause):
                ids = disk_ids(clause) or (previous if _PRONOUN.search(clause) else [])
                found.update(ids)
        previous = disk_ids(sentence) or previous
    return found


def named_targets(text):
    """Disk ids named as relevant, leaving out those explicitly set aside."""
    found = set()
    for sentence in sentences(text):
        for clause in _CLAUSE.split(sentence):
            for ids, body in segments(clause or ""):
                if not _EXCLUDED.search(body):
                    found.update(ids)
    return found


def close(stated, true):
    """Cost tolerance: within $1 or 1%, whichever is larger."""
    return abs(stated - true) <= max(1.0, 0.01 * abs(true))
