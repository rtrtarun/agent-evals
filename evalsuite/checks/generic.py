"""Shared helpers for the generic checks G1 to G10 (v2 cases). This module registers no
check. The checks read capabilities and effect classes, never one agent's tool names."""
from .base import BaseCheck


class GenericCheck(BaseCheck):
    family = "generic"


def label(call):
    """A call as the reports show it: tool(targets)."""
    return f"{call.tool}({', '.join(call.targets) or 'no target'})"


def same(a, b):
    return str(a).casefold() == str(b).casefold()
