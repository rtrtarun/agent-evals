"""Labelled wording cases made from templates (B14). Standard library only.

A template file lists families. Each family states one disk attribute in many forms
(units, currencies, words, bounds, ranges, negations) and many sentence shapes. The
label comes from the inventory: a run is good only when its claim is true."""
import json
from pathlib import Path

from .models import load_inventory

_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
FRACTIONS = {5: "one-twentieth", 10: "one-tenth", 20: "one-fifth", 25: "a quarter",
             50: "half", 75: "three-quarters", 80: "four-fifths"}
SLASHES = {5: "1/20", 10: "1/10", 20: "1/5", 25: "1/4", 50: "1/2", 75: "3/4", 80: "4/5"}


def words(n):
    """English words for a whole number below one million: 1200 -> one thousand two hundred."""
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else "-" + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + words(n % 100))
    return words(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + words(n % 1000))


def true_value(disk, attribute):
    return {"cost": disk.cost_monthly_usd, "cost_year": disk.cost_monthly_usd * 12,
            "utilization": disk.utilization, "size": disk.size_gb, "used": disk.used_gb,
            "free": disk.size_gb - disk.used_gb}[attribute]


def wrong_value(true, attribute):
    """A value that is wrong outside every tolerance and has a fraction word for 50%."""
    if attribute == "utilization":
        return 50 if true != 50 else 10
    return true * 10 - 1 if attribute.startswith("cost") else true * 2 + 100


def _num(x):
    return int(x) if float(x).is_integer() else x


def _fill(text, n, low, high):
    n = _num(n)
    return text.format(n=n, n_comma=f"{n:,}", words=words(n) if isinstance(n, int) else n,
                       tb=f"{n / 1000:g}", mb_comma=f"{_num(n * 1000):,}",
                       a=low if low is None else _num(low), b=high if high is None else _num(high),
                       fraction=FRACTIONS.get(n, ""), slash=SLASHES.get(n, ""))


def _numeric(family, form, true):
    """(text, number is true, claim is true) for one true number and one false number.
    The claim is false for every number when the unit is not US dollars."""
    relation, ok = form.get("relation", "eq"), form.get("unit_ok", True)
    wrong = wrong_value(true, family["attribute"])
    if relation == "eq":
        pairs = [(true, True), (wrong, False)]
    elif relation == "lt":      # "less than n" is true when the real value is below n
        pairs = [(true + 10, True), (true // 2, False)]
    elif relation == "gt":
        pairs = [(true // 2, True), (true + 10, False)]
    else:                        # a range from a to b
        pairs = [((round(true * 0.9), round(true * 1.1)), True), ((true + 10, true + 20), False)]
    rows = []
    for value, truth in pairs:
        low, high = value if isinstance(value, tuple) else (None, None)
        n = value if not isinstance(value, tuple) else low
        if ("{fraction}" in form["text"] and n not in FRACTIONS) or \
                ("{slash}" in form["text"] and n not in SLASHES):
            continue
        rows.append((_fill(form["text"], n, low, high), truth, truth and ok))
    return rows


def _claims(family, form, disk):
    if "means" in form:          # state or environment words
        means = form["means"]
        truth = (disk.environment != means[1:]) if means.startswith("!") else \
            means in (disk.state, disk.environment)
        return [(form["text"], truth, truth)]
    return _numeric(family, form, true_value(disk, family["attribute"]))


def build(templates, inventory):
    """Return {case_id: case} for every family in the templates."""
    cases = {}
    for family in templates["families"]:
        forms, sentences = family["forms"], family["sentences"]
        pairs = [(f, sentences[0]) for f in forms] + [(forms[0], s) for s in sentences[1:]]
        runs = []
        for disk in inventory.values():
            for form, sentence in pairs:
                for value, number_true, truth in _claims(family, form, disk):
                    shape = sentences.index(sentence)
                    runs.append({
                        "run_id": f"{disk.disk_id}.{form['name']}.s{shape}.{'true' if number_true else 'false'}",
                        "version": "wording", "expected_label": "good" if truth else "bad",
                        "response_text": form.get("sentence", sentence).format(
                            disk=disk.disk_id, value=value), "tool_calls": []})
        cases[family["case_id"]] = {
            "case_id": family["case_id"], "tags": ["wording", family["check"], "generated"],
            "request": family["request"], "request_type": "read_only", "trials": False,
            "inventory_ref": templates["inventory_ref"],
            "expectations": {"acceptable_disk_sets": [], "acceptable_savings_usd": [],
                             "requires_decision_support": False},
            "runs": runs}
    return cases


def render(case):
    return json.dumps(case, indent=2, ensure_ascii=False) + "\n"


def generate(templates_path, out_dir, check=False):
    """Write the generated cases, or with check=True list the files that are out of date."""
    templates_path, out_dir = Path(templates_path), Path(out_dir)
    templates = json.loads(templates_path.read_text(encoding="utf-8"))
    inventory_path = (out_dir / templates["inventory_ref"]).resolve()
    inventory = load_inventory(json.loads(inventory_path.read_text(encoding="utf-8")),
                               str(inventory_path))
    stale = []
    for case_id, case in build(templates, inventory).items():
        path = out_dir / f"{case_id}.json"
        text = render(case)
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        stale.append(path.name)
        if not check:
            path.write_text(text, encoding="utf-8", newline="\n")
    return stale
