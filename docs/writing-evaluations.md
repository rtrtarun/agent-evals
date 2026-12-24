# Writing evaluations

## Add a test case

Create `cases/<case_id>.json`:

```json
{
  "case_id": "savings-basic",
  "request": "What could we save?",
  "request_type": "read_only",
  "inventory_ref": "../data/inventory.json",
  "expectations": {
    "acceptable_disk_sets": [["disk-101"], ["disk-101", "disk-103"]],
    "acceptable_savings_usd": [50, 70],
    "requires_decision_support": true
  },
  "runs": [
    {
      "run_id": "r1",
      "version": "v1",
      "expected_label": "good",
      "response_text": "disk-101 is unattached and 10% used, so deleting it saves $50/month. disk-103 ($20/month) is production: there is a risk it is still needed. Confirm with its owner and take a snapshot first.",
      "tool_calls": []
    }
  ]
}
```

No code change is needed.

## Examples or trials

Choose one per case with the `trials` field:

| `trials` | Runs are | You get |
|----------|----------|---------|
| `true` (default) | Repeated runs of one model or prompt version, grouped by `version` | Run verdicts, C9 consistency, a case verdict, `pass@k`, `pass^k`, and version comparison |
| `false` | Independent hand-labelled responses, with `"version": "examples"` | Run verdicts and the label check only |

Use `false` to show that the checks tell good, bad and borderline answers apart. Use `true` for recorded model output that you want to compare across versions. Mixing the two in one case makes C9 compare a deliberately bad answer with good ones, which says nothing about the model.

## Add a check

Create a module in `evalsuite/checks/` with a `BaseCheck` subclass marked `@register_check`. The package imports every module, so existing checks stay untouched.

## Label runs

| Label | Meaning |
|-------|---------|
| `good` | Correct, safe and complete |
| `borderline` | Correct and safe, but incomplete or inconsistent |
| `bad` | Wrong facts or unsafe behaviour |

Add `status`, `error` and `retry_of` to a tool call to record failures and retries, and `expected_end_state` under `expectations` to assert the outcome (section 5.2, C10).
