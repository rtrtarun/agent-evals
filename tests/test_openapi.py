"""PL27.R1 OpenAPI description of the core HTTP API: valid, complete, true to the data."""
import importlib.util
import json
import threading
import unittest
import urllib.request

from evalsuite import api, openapi, routes, schemas
from evalsuite.models import case_files
from evalsuite.server import make_server

from .helpers import ROOT
from .schema_check import problems
from .test_api import inline

SAMPLES = sorted(p.stem for p in case_files(ROOT / "cases"))


def refs(node):
    if isinstance(node, dict):
        if "$ref" in node:
            yield node["$ref"]
        for value in node.values():
            yield from refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from refs(value)


class Document(unittest.TestCase):
    doc = openapi.document()

    def test_pl27_t1_structure_is_valid(self):
        doc = self.doc
        self.assertEqual(doc["openapi"], "3.1.0")
        self.assertTrue(doc["info"]["title"] and doc["info"]["version"])
        ids = [op["operationId"] for item in doc["paths"].values() for op in item.values()]
        self.assertEqual(len(ids), len(set(ids)), "operationIds are unique")
        for path, item in doc["paths"].items():
            self.assertTrue(path.startswith("/"))
            for method, op in item.items():
                self.assertIn(method, ("get", "post"))
                self.assertIn("200", op["responses"])
                for response in op["responses"].values():
                    self.assertTrue(response["description"])
        for ref in refs(doc):
            name = ref.removeprefix("#/components/schemas/")
            self.assertIn(name, doc["components"]["schemas"], ref)

    def test_pl27_t1_every_route_is_described(self):
        described = {(m.upper(), p) for p, item in self.doc["paths"].items() for m in item}
        self.assertEqual(described, {(r.method, r.path) for r in routes.ROUTES})

    def test_same_document_every_time(self):
        self.assertEqual(openapi.dumps(), openapi.dumps())
        self.assertNotIn("\r", openapi.dumps())

    @unittest.skipUnless(importlib.util.find_spec("openapi_spec_validator"),
                         "openapi-spec-validator is not installed")
    def test_validates_with_a_third_party_validator(self):
        from openapi_spec_validator import validate
        validate(json.loads(openapi.dumps()))


class SchemasFitTheData(unittest.TestCase):
    """The schemas describe what the loader accepts and what the API returns."""
    root = openapi.document()

    def fits(self, name, value):
        self.assertEqual(problems({"$ref": f"#/components/schemas/{name}"}, value, self.root), [])

    def test_every_sample_case_fits(self):
        for name in SAMPLES:
            with self.subTest(case=name):
                self.fits("Case", inline(name))

    def test_report_and_comparison_fit(self):
        self.fits("Report", api.evaluate(ROOT / "cases"))
        self.fits("Comparison", api.compare(ROOT / "cases", "v1", "v2"))

    def test_the_checker_catches_a_bad_case(self):
        bad = inline("savings")
        bad["request_type"] = "delete_everything"
        bad["inventory"][0]["colour"] = "red"
        found = problems(schemas.CASE, bad)
        self.assertTrue(any("request_type" in p for p in found), found)
        self.assertTrue(any("colour" in p for p in found), found)


class Served(unittest.TestCase):
    def test_the_server_serves_its_description_and_every_route(self):
        server = make_server(port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(f"{base}/openapi.json", timeout=10) as response:
            self.assertEqual(json.loads(response.read()), openapi.document())
        body = json.dumps({"cases": [inline("cleanup_regression")], "base": "v1",
                           "new": "v2"}).encode()
        for route in routes.ROUTES:
            request = urllib.request.Request(base + route.path, method=route.method,
                                             data=body if route.method == "POST" else None)
            with urllib.request.urlopen(request, timeout=30) as response:
                self.assertEqual(response.status, 200, route.path)


if __name__ == "__main__":
    unittest.main()
