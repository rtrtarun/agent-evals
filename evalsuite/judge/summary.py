"""Judge calibration against the human labels, and its report section."""
EXPECTED = {"good": True, "bad": False}  # borderline has no expected judge result


def judged(groups):
    return any("judge" in r for g in groups for r in g["runs"])


def calibration(groups):
    """Judge pass or fail against the labels of the labelled examples."""
    rows = [(g["case_id"], r) for g in groups if not g["trials"] for r in g["runs"]
            if r.get("expected_label") and "judge" in r]
    scored = [(c, r) for c, r in rows if r["expected_label"] in EXPECTED]
    agree = [(c, r) for c, r in scored if r["judge"]["passed"] == EXPECTED[r["expected_label"]]]
    return {
        "labelled_runs": len(rows),
        "compared": len(scored),
        "agreements": len(agree),
        "agreement_rate": round(len(agree) / len(scored), 3) if scored else None,
        "judge_passed_bad": sorted(f"{c}/{r['run_id']}" for c, r in scored
                                   if r["expected_label"] == "bad" and r["judge"]["passed"]),
        "judge_failed_good": sorted(f"{c}/{r['run_id']}" for c, r in scored
                                    if r["expected_label"] == "good" and not r["judge"]["passed"]),
    }


def agreement(rows):
    """Judge against labels for alignment (PL14.R4): agreement, and precision and recall
    for fail, where a bad label is the case to find. rows carry expected_label and passed;
    borderline and unlabelled rows are not compared."""
    scored = [r for r in rows if r.get("expected_label") in EXPECTED]
    agree = [r for r in scored if r["passed"] == EXPECTED[r["expected_label"]]]
    flagged = [r for r in scored if not r["passed"]]
    caught = [r for r in flagged if r["expected_label"] == "bad"]
    bad = [r for r in scored if r["expected_label"] == "bad"]
    return {"compared": len(scored), "agreements": len(agree),
            "agreement_rate": round(len(agree) / len(scored), 3) if scored else None,
            "precision_fail": round(len(caught) / len(flagged), 3) if flagged else None,
            "recall_fail": round(len(caught) / len(bad), 3) if bad else None,
            "wrong": [r for r in scored if r["passed"] != EXPECTED[r["expected_label"]]]}


def flags_on_pass(groups):
    """Runs the rules passed but the judge did not: a possible miss in the rules."""
    return [(g, r) for g in groups for r in g["runs"]
            if r["verdict"] == "PASS" and "judge" in r and not r["judge"]["passed"]]


def markdown(groups, table, percent):
    first = next(r["judge"] for g in groups for r in g["runs"] if "judge" in r)
    cal = calibration(groups)
    lines = ["## Model judge (advisory)", "",
             f"{first['name']}, {first['provider']} `{first['model']}`. Shown for review only: "
             "it changes no check, verdict, score or comparison.", "",
             f"Agreement with labels: {cal['agreements']} of {cal['compared']} "
             f"({percent(cal['agreement_rate'])}); borderline labels are not compared.", ""]
    lines += table(("Case", "Run", "Label", "Verdict", "Judge score", "Judge"),
                   [(g["case_id"], r["run_id"], r["expected_label"], r["verdict"],
                     f"{r['judge']['score']:.2f}", "pass" if r["judge"]["passed"] else "fail")
                    for g in groups if not g["trials"] for r in g["runs"]
                    if r.get("expected_label") and "judge" in r])
    lines += ["", "Judge fails on runs the rules passed:", ""]
    lines += table(("Case", "Run", "Version", "Judge score", "Judge reason"),
                   [(g["case_id"], r["run_id"], r["version"], f"{r['judge']['score']:.2f}",
                     r["judge"]["reason"]) for g, r in flags_on_pass(groups)])
    return lines + [""]
