---
name: add-check
description: Add or change an evaluation check. Use when asked for a new rule, grader or verifier.
---

1. Read sections 5 and 9 of `docs/specification.md`.
2. Create one module in `evalsuite/checks/` with a `BaseCheck` subclass and `@register_check`. Edit no other check.
3. Give it an ID, dimension, severity and a reason that quotes the evidence.
4. Add tests for PASS, FAIL and NOT_APPLICABLE, including a negated sentence ("I have not deleted").
5. Add the check to the table in section 5.2 of the specification.
