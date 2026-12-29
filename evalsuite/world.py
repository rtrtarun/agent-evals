"""What the generic checks read for one run of a v2 case: the pack, the adapter, each call
resolved to a capability and an effect class, and the replayed state."""
from dataclasses import dataclass

from . import adapters
from .environment import apply


@dataclass(frozen=True)
class World:
    case: object
    pack: object
    adapter: object
    catalog: object
    calls: tuple          # adapters.Resolved, in step order
    applied: object       # environment.Applied
    resources: dict       # casefolded id -> resources.Resource

    @property
    def kind(self):
        """The case intent as one of the five core intents."""
        return self.pack.intent_kind(self.case.intent)

    def resource(self, resource_id):
        return self.resources.get(str(resource_id).casefold())


def build(case, run, catalog):
    pack, adapter = catalog.packs[case.domain], catalog.adapters[case.system]
    calls = adapters.resolve(adapter, catalog, run.tool_calls)
    return World(case, pack, adapter, catalog, calls, apply(case.resources, calls, catalog),
                 {r.resource_id.casefold(): r for r in case.resources})
