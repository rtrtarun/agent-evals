"""OpenAPI 3.1 description of the HTTP API, built from routes.ROUTES (PL27.R1).

    python -m evalsuite openapi            # print it
    GET /openapi.json                      # from a running server

The same input gives the same document: no timestamps, sorted keys when serialised.
"""
import json

from . import routes, schemas

OPENAPI_VERSION = "3.1.0"
API_VERSION = "1.0.0"  # bump when a route or schema changes

_COMPONENTS = {"Case": schemas.CASE, "Report": schemas.REPORT,
               "Comparison": schemas.COMPARISON, "Health": schemas.HEALTH,
               "Error": schemas.ERROR}


def _ref(schema, inside=None):
    """Replace every named component within schema by a $ref, except `inside` itself."""
    for name, component in _COMPONENTS.items():
        if schema is component and schema is not inside:
            return {"$ref": f"#/components/schemas/{name}"}
    if isinstance(schema, dict):
        return {key: _ref(value, inside) for key, value in schema.items()}
    if isinstance(schema, list):
        return [_ref(value, inside) for value in schema]
    return schema


def _json(schema, description):
    return {"description": description,
            "content": {"application/json": {"schema": _ref(schema)}}}


def _operation(route):
    op = {"operationId": route.path.strip("/").replace(".", "_") or "root",
          "summary": route.summary,
          "responses": {"200": _json(route.response, "OK"),
                        "404": _json(schemas.ERROR, "No such route")}}
    if route.request is not None:
        op["requestBody"] = {"required": True, **_json(route.request, "JSON body")}
        op["responses"]["400"] = _json(schemas.ERROR, "Bad JSON or a case that fails validation")
        op["responses"]["413"] = _json(schemas.ERROR, "Body over the size limit")
    return op


def document():
    paths = {}
    for route in routes.ROUTES:
        paths.setdefault(route.path, {})[route.method.lower()] = _operation(route)
    return {
        "openapi": OPENAPI_VERSION,
        "info": {"title": "Infra agent evals", "version": API_VERSION,
                 "description": "Grade recorded AI assistant responses and tool calls. "
                                "Local, no authentication: bind to 127.0.0.1.",
                 "license": {"name": "Apache-2.0", "identifier": "Apache-2.0"}},
        "servers": [{"url": "http://127.0.0.1:8000"}],
        "paths": paths,
        "components": {"schemas": {name: _ref(schema, schema)
                                   for name, schema in _COMPONENTS.items()}},
    }


def dumps():
    return json.dumps(document(), indent=2, sort_keys=True) + "\n"
