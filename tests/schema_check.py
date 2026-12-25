"""A small JSON Schema checker for the keywords evalsuite/schemas.py uses. Test-only.

Returns a list of problems, empty when the instance fits. Standard library only, so the
schemas can be checked against real cases, reports and comparisons without installs.
"""
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is(kind, value):
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, _TYPES[kind])


def problems(schema, value, root=None, where="$"):
    root = root or schema
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[1]
        return problems(root["components"]["schemas"][name], value, root, where)
    found = []
    kinds = schema.get("type")
    if kinds and not any(_is(k, value) for k in ([kinds] if isinstance(kinds, str) else kinds)):
        return [f"{where}: expected {kinds}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        found.append(f"{where}: {value!r} not in {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        found.append(f"{where}: {value!r} is not {schema['const']!r}")
    if "minimum" in schema and _is("number", value) and value < schema["minimum"]:
        found.append(f"{where}: below minimum")
    if "exclusiveMinimum" in schema and _is("number", value) and value <= schema["exclusiveMinimum"]:
        found.append(f"{where}: not above exclusiveMinimum")
    if "oneOf" in schema:
        fits = sum(not problems(s, value, root, where) for s in schema["oneOf"])
        if fits != 1:
            found.append(f"{where}: fits {fits} of oneOf, needs exactly 1")
    if isinstance(value, dict):
        found += [f"{where}: missing {k}" for k in schema.get("required", []) if k not in value]
        props = schema.get("properties", {})
        for key, item in value.items():
            if key in props:
                found += problems(props[key], item, root, f"{where}.{key}")
            elif schema.get("additionalProperties") is False:
                found.append(f"{where}: unexpected {key}")
            if "propertyNames" in schema:
                found += problems(schema["propertyNames"], key, root, f"{where} key {key}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            found.append(f"{where}: fewer than {schema['minItems']} items")
        if "items" in schema:
            for index, item in enumerate(value):
                found += problems(schema["items"], item, root, f"{where}[{index}]")
    return found
