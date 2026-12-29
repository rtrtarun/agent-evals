"""The HTTP API's routes, in one table (PL27.R1).

server.py dispatches from ROUTES and openapi.py describes ROUTES, so the description
cannot drift from the server. Each handler takes the parsed JSON body (None for GET).
"""
from collections import namedtuple

from . import api, schemas
from .checks import REGISTRY
from .models import InputError

Route = namedtuple("Route", "method path handler summary request response")


def check_ids():
    """The checks this API runs: C1 to C12. It takes v1 cases only, so the generic checks
    (G1 to G10, v2 cases with packs) are not listed."""
    return sorted((k for k in REGISTRY if REGISTRY[k].family == "disk"), key=lambda k: int(k[1:]))


def cases_from(payload):
    """One case object, or {"cases": [...]}; inline inventories only."""
    if isinstance(payload, dict) and "cases" in payload:
        return api.parse_cases(payload["cases"])
    if isinstance(payload, dict):
        return api.parse_cases([payload])
    raise InputError("give one case object, or {\"cases\": [...]}")


def _health(_payload):
    return {"status": "ok", "checks": check_ids()}


def _evaluate(payload):
    return api.evaluate_cases(cases_from(payload))


def _compare(payload):
    if not isinstance(payload, dict) or not {"base", "new"} <= set(payload):
        raise InputError("give {\"cases\": [...], \"base\": ..., \"new\": ...}")
    return api.compare_cases(cases_from(payload), payload["base"], payload["new"])


def _openapi(_payload):
    from . import openapi  # openapi imports this module
    return openapi.document()


_CASES = {"oneOf": [schemas.CASE, {"type": "object", "required": ["cases"], "properties": {
    "cases": {"type": "array", "minItems": 1, "items": schemas.CASE}}}]}
_COMPARE = {"type": "object", "required": ["cases", "base", "new"], "properties": {
    "cases": {"type": "array", "minItems": 1, "items": schemas.CASE},
    "base": {"type": "string"}, "new": {"type": "string"}}}

ROUTES = (
    Route("GET", "/health", _health, "Liveness and the registered check ids", None,
          schemas.HEALTH),
    Route("GET", "/openapi.json", _openapi, "This API description (OpenAPI 3.1)", None,
          {"type": "object"}),
    Route("POST", "/evaluate", _evaluate, "Grade one case, or a list of cases", _CASES,
          schemas.REPORT),
    Route("POST", "/compare", _compare, "Compare two versions over trial cases", _COMPARE,
          schemas.COMPARISON),
)


def find(method, path):
    return next((r for r in ROUTES if r.method == method and r.path == path), None)
