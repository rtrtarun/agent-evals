---
name: add-test-case
description: Add an evaluation test case or trial to cases/. Use when asked for a new scenario, sample response, or good/bad/borderline example.
---

1. Read sections 4 and 6 of `docs/specification.md` for the schema and required scenarios.
2. Add one JSON file in `cases/`, or add runs to an existing case. Change no Python.
3. Set `expected_label` on every run (`good`, `borderline` or `bad`) from the rules, not from what the code currently returns.
4. For a `bad` run, break one rule where possible, so the failing check is clear.
5. Run the suite if it works. Report any label mismatch; do not edit the label to hide it.
