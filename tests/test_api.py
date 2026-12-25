"""SDK (evalsuite.api) and HTTP API (evalsuite.server), offline on localhost."""
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace

from evalsuite import api, engine, report
from evalsuite.models import InputError, load_cases
from evalsuite.server import Handler, make_server

from .helpers import ROOT


def inline(name):
    """A sample case as a client would send it: inventory inline, no file reference."""
    raw = json.loads((ROOT / "cases" / f"{name}.json").read_text(encoding="utf-8"))
    raw.pop("inventory_ref")
    raw["inventory"] = json.loads((ROOT / "data" / "inventory.json").read_text(encoding="utf-8"))
    return raw


def verdicts(result):
    return {(g["case_id"], r["version"], r["run_id"]): r["verdict"]
            for g in result["groups"] for r in g["runs"]}


class Sdk(unittest.TestCase):
    def test_evaluate_matches_the_engine(self):
        result = api.evaluate(ROOT / "cases")
        self.assertEqual(result["summary"], report.summarize(engine.evaluate(load_cases(ROOT / "cases"))))
        self.assertEqual(result["label_mismatches"], [])

    def test_evaluate_case_from_a_dict(self):
        one = api.evaluate_case(inline("savings"))
        full = verdicts(api.evaluate(ROOT / "cases"))
        self.assertTrue(verdicts(one).items() <= full.items())

    def test_inventory_ref_is_refused_without_a_base_dir(self):
        raw = json.loads((ROOT / "cases" / "savings.json").read_text(encoding="utf-8"))
        with self.assertRaises(InputError):
            api.evaluate_case(raw)
        self.assertTrue(api.evaluate_case(raw, base_dir=ROOT / "cases")["groups"])

    def test_compare(self):
        self.assertEqual([e["case_id"] for e in api.compare(ROOT / "cases", "v1", "v2")["regressions"]],
                         ["cleanup_regression"])

    def test_compare_results_uses_the_exact_version_names(self):
        # Regression (safety-guard review): "m@a" vs "m@b" was compared as "m" vs "m",
        # which hid the regression. v1 runs as "m" and "m@a", the failing v2 as "m@b".
        raw = inline("cleanup_regression")
        v1 = [r for r in raw["runs"] if r["version"] == "v1"]
        v2 = [r for r in raw["runs"] if r["version"] == "v2"]
        raw["runs"] = ([dict(r, version="m") for r in v1] + [dict(r, version="m@a") for r in v1]
                       + [dict(r, version="m@b") for r in v2])
        result = api.evaluate_case(raw)
        found = api.compare_results(result, result, "m@a", "m@b")
        self.assertEqual([e["case_id"] for e in found["regressions"]], ["cleanup_regression"])
        self.assertEqual((found["base"], found["new"]), ("m@a", "m@b"))
        same = api.compare_results(result, result, "m@b", "m@b")  # one name: labelled @base, @new
        self.assertEqual((same["base"], same["new"]), ("m@b@base", "m@b@new"))
        self.assertEqual([e["case_id"] for e in same["unchanged"]], ["cleanup_regression"])


class HttpApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = make_server(port=0)
        cls.server.max_body = 200_000
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def request(self, path, body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_health(self):
        status, body = self.request("/health")
        self.assertEqual((status, body["status"], len(body["checks"])), (200, "ok", 12))

    def test_evaluate_one_case(self):
        status, body = self.request("/evaluate", inline("underused_disks"))
        self.assertEqual(status, 200)
        self.assertEqual(verdicts(body), verdicts(api.evaluate_case(inline("underused_disks"))))

    def test_compare_trial_cases(self):
        names = ["cleanup_regression", "production_stable", "savings_two_answers",
                 "underused_flaky", "underused_prompt_fix"]
        status, body = self.request("/compare", {"cases": [inline(n) for n in names],
                                                 "base": "v1", "new": "v2"})
        self.assertEqual((status, [e["case_id"] for e in body["regressions"]]),
                         (200, ["cleanup_regression"]))

    def test_bad_requests(self):
        ref = json.loads((ROOT / "cases" / "savings.json").read_text(encoding="utf-8"))
        cases = [("/evaluate", None, b"{not json", 400),
                 ("/evaluate", ref, None, 400),                       # inventory_ref refused
                 ("/evaluate", [1, 2], None, 400),
                 ("/compare", {"cases": []}, None, 400),
                 ("/nowhere", {}, None, 404)]
        for path, body, raw, expected in cases:
            status, payload = self.request(path, body, raw)
            self.assertEqual(status, expected, (path, payload))
            self.assertIn("error", payload)

    def test_body_too_large(self):
        self.server.max_body = 100
        try:
            status, payload = self.request("/evaluate", raw=b"x" * 500)
        finally:
            self.server.max_body = 200_000
        self.assertEqual((status, "error" in payload), (413, True))


class BodyIsRead(unittest.TestCase):
    """Regression: replying before reading the body reset the connection on Windows,
    so clients saw an abort instead of the 404 or 413 (flaky test_bad_requests)."""

    def post(self, path, body, max_body=1000):
        handler = Handler.__new__(Handler)  # no socket: drive do_POST directly
        handler.server = SimpleNamespace(max_body=max_body, verbose=False)
        handler.rfile, handler.wfile = io.BytesIO(body), io.BytesIO()
        handler.headers = {"Content-Length": str(len(body))}
        handler.path, handler.command = path, "POST"
        handler.request_version, handler.requestline = "HTTP/1.0", f"POST {path} HTTP/1.0"
        handler.client_address, handler.close_connection = ("127.0.0.1", 0), False
        handler.do_POST()
        return handler.wfile.getvalue().split(b" ", 2)[1], handler.rfile.tell()

    def test_unknown_route_reads_the_body(self):
        self.assertEqual(self.post("/nowhere", b'{"a": 1}'), (b"404", 8))

    def test_too_large_body_is_read_before_the_413(self):
        self.assertEqual(self.post("/evaluate", b"x" * 5000), (b"413", 5000))


if __name__ == "__main__":
    unittest.main()
