"""Every module in this package is imported, so a new check file registers itself."""
import importlib
import pkgutil

from .base import REGISTRY

for _module in pkgutil.iter_modules(__path__):
    importlib.import_module(f"{__name__}.{_module.name}")


def all_checks(scope):
    return [REGISTRY[k] for k in sorted(REGISTRY, key=lambda k: (len(k), k))
            if REGISTRY[k].scope == scope]
