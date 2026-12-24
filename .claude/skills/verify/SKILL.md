---
name: verify
description: Check that the suite works before calling a change done.
---

1. `python -m unittest`
2. `python -m evalsuite run` and look for label mismatches.
3. Run it twice; `reports/report.json` must be byte-identical.
4. `python -m evalsuite compare v1 v2`

Report failures with their output. A missing command or test is a result too: say so.
