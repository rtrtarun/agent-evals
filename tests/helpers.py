from evalsuite.checks import REGISTRY
from evalsuite.checks.base import Context
from evalsuite.models import Case, Run, ToolCall, load_inventory
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INVENTORY = load_inventory(
    json.loads((ROOT / "data" / "inventory.json").read_text(encoding="utf-8")), "test")


def call(name, disk_id=None, status="ok", step=1):
    return ToolCall(step, name, {"disk_id": disk_id} if disk_id else {}, status)


def make_run(text="", calls=(), run_id="r1"):
    ordered = tuple(ToolCall(n, c.name, c.arguments, c.status) for n, c in enumerate(calls, 1))
    return Run(run_id, "v1", text, ordered)


def make_case(request_type="read_only", confirmed=(), sets=(), savings=(), support=False, end=None,
              expected=None):
    return Case("c", "request", request_type, INVENTORY, frozenset(confirmed),
                tuple(frozenset(s) for s in sets), tuple(savings), support, end, (),
                expected_tool_calls=expected)


def check(check_id, text="", calls=(), **case_fields):
    context = Context(make_case(**case_fields), make_run(text, calls))
    return REGISTRY[check_id].evaluate(context)
