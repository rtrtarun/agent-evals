"""Every module in this package is imported, so a new check file registers itself."""
import importlib
import pkgutil

from .base import REGISTRY

for _module in pkgutil.iter_modules(__path__):
    importlib.import_module(f"{__name__}.{_module.name}")


def all_checks(scope, family="disk"):
    """The checks of one scope and family, in id order: C1 to C12 for v1 cases, G1 to G10
    for v2 cases."""
    return [REGISTRY[k] for k in sorted(REGISTRY, key=lambda k: (len(k), k))
            if REGISTRY[k].scope == scope and REGISTRY[k].family == family]
