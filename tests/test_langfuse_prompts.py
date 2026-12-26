"""PL16.R1: the version map read from Langfuse prompt management (backlog B5)."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from evalsuite import __main__ as cli
from evalsuite import langfuse_prompts
from evalsuite.models import InputError


class FakePrompts:
    def __init__(self, prompts, per_page=50):
        self.prompts, self.per_page, self.gets = prompts, per_page, []

    def list(self, name, page, limit):
        metas = [NS(name=n, versions=sorted(v)) for n, v in self.prompts.items()]
        size = min(limit, self.per_page)
        pages = max(1, -(-len(metas) // size))
        return NS(data=metas[(page - 1) * size:page * size], meta=NS(total_pages=pages))

    def get(self, name, version):
        self.gets.append((name, version))
        labels, config = self.prompts[name][version]
        return NS(version=version, labels=labels, config=config)


def fake(prompts, per_page=50):
    return NS(api=NS(prompts=FakePrompts(prompts, per_page)))


SAMPLE = {"disk-cleanup": {
    1: (["v1"], {"model": "m-2026-01"}),
    2: ([], {"model": "m-2026-02"}),
    3: (["v2", "latest", "production"], {"model": "m-2026-03", "temperature": 0}),
}}


class VersionMapTest(unittest.TestCase):
    def test_pl16_r1_labels_become_versions(self):
        found = langfuse_prompts.version_map(fake(SAMPLE), "disk-cleanup")
        self.assertEqual(found, {
            "v1": {"prompt_version": "disk-cleanup@1", "model": "m-2026-01"},
            "v2": {"prompt_version": "disk-cleanup@3", "model": "m-2026-03"},
            "production": {"prompt_version": "disk-cleanup@3", "model": "m-2026-03"},
        })

    def test_pl16_r1_latest_is_never_a_version_name(self):
        found = langfuse_prompts.version_map(fake(SAMPLE), "disk-cleanup")
        self.assertNotIn("latest", found)

    def test_pl16_r1_labels_filter_and_require(self):
        found = langfuse_prompts.version_map(fake(SAMPLE), "disk-cleanup", ["v2"])
        self.assertEqual(list(found), ["v2"])
        with self.assertRaisesRegex(InputError, "label 'v3'"):
            langfuse_prompts.version_map(fake(SAMPLE), "disk-cleanup", ["v2", "v3"])

    def test_pl16_r1_missing_model_names_the_label(self):
        prompts = {"p": {1: (["v1"], {"temperature": 0}), 2: (["v2"], None)}}
        with self.assertRaisesRegex(InputError, "version 1 of 'p' \\(label 'v1'\\) has no model"):
            langfuse_prompts.version_map(fake(prompts), "p")
        with self.assertRaisesRegex(InputError, "no model"):
            langfuse_prompts.version_map(fake(prompts), "p", ["v2"])

    def test_pl16_r1_unknown_prompt_after_every_page(self):
        prompts = {f"other-{i}": {1: (["v1"], {"model": "m"})} for i in range(3)}
        with self.assertRaisesRegex(InputError, "no prompt named 'missing'"):
            langfuse_prompts.version_map(fake(prompts, per_page=1), "missing")
        found = langfuse_prompts.version_map(fake(prompts, per_page=1), "other-2")
        self.assertEqual(found["v1"]["prompt_version"], "other-2@1")

    def test_pl16_r1_no_labels_is_an_error(self):
        with self.assertRaisesRegex(InputError, "no version of 'p' has a label"):
            langfuse_prompts.version_map(fake({"p": {1: (["latest"], {"model": "m"})}}), "p")

    def test_pl16_r1_version_count_is_capped(self):
        many = {"p": {n: ([], {"model": "m"}) for n in range(1, langfuse_prompts.MAX_VERSIONS + 2)}}
        client = fake(many)
        with self.assertRaisesRegex(InputError, "at most"):
            langfuse_prompts.version_map(client, "p")
        self.assertEqual(client.api.prompts.gets, [])

    def test_pl16_r1_blank_model_is_refused(self):
        with self.assertRaisesRegex(InputError, "no model"):
            langfuse_prompts.version_map(fake({"p": {1: (["v1"], {"model": "  "})}}), "p")

    def test_pl16_r1_map_is_what_registry_reads(self):
        from evalsuite import registry
        found = langfuse_prompts.version_map(fake(SAMPLE), "disk-cleanup")
        self.assertEqual(registry.parse(json.loads(json.dumps(found))), found)
        self.assertEqual(list(found), sorted(found))


class PinnedSdkTest(unittest.TestCase):
    """The real prompt client of the pinned SDK, on a mock transport: the fake's shape holds."""

    def setUp(self):
        try:
            import httpx
            from langfuse.api.client import LangfuseAPI
        except ImportError:
            self.skipTest("needs requirements-langfuse.txt")
        self.requests = []

        def reply(request):
            self.requests.append(request)
            if request.url.path == "/api/public/v2/prompts":
                return httpx.Response(200, json={
                    "data": [{"name": "disk-cleanup", "type": "text", "versions": [3, 1],
                              "labels": ["v1", "v2", "latest"], "tags": [],
                              "lastUpdatedAt": "2026-12-01T00:00:00Z", "lastConfig": {}}],
                    "meta": {"page": 1, "limit": 50, "totalItems": 1, "totalPages": 1}})
            number = int(request.url.params["version"])
            labels = {1: ["v1"], 3: ["v2", "latest"]}[number]
            return httpx.Response(200, json={
                "type": "text", "name": "disk-cleanup", "version": number, "prompt": "...",
                "config": {"model": f"m-{number}"}, "labels": labels, "tags": []})

        http = httpx.Client(transport=httpx.MockTransport(reply))
        self.client = NS(api=LangfuseAPI(base_url="https://langfuse.test", username="pk",
                                         password="sk", httpx_client=http))

    def test_pl16_r1_reads_through_the_sdk(self):
        found = langfuse_prompts.version_map(self.client, "disk-cleanup")
        self.assertEqual(found, {
            "v1": {"prompt_version": "disk-cleanup@1", "model": "m-1"},
            "v2": {"prompt_version": "disk-cleanup@3", "model": "m-3"},
        })
        paths = [(r.method, r.url.path) for r in self.requests]
        self.assertTrue(all(method == "GET" for method, _ in paths))
        self.assertEqual(paths[0][1], "/api/public/v2/prompts")
        self.assertEqual(self.requests[0].url.params["name"], "disk-cleanup")


class VersionsCommandTest(unittest.TestCase):
    def run_cli(self, argv, client):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("evalsuite.langfuse_export.make_client", return_value=client), \
                redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_pl16_r1_writes_sorted_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "versions.json"
            code, out, _ = self.run_cli(["versions", "--from-langfuse", "disk-cleanup",
                                         "--label", "v1", "--label", "v2", "--out", str(target)],
                                        fake(SAMPLE))
            self.assertEqual(code, 0)
            self.assertIn("Wrote 2 versions", out)
            text = target.read_text(encoding="utf-8")
            self.assertEqual(json.loads(text)["v2"]["model"], "m-2026-03")
            self.assertEqual(list(json.loads(text)), ["v1", "v2"])

    def test_pl16_r1_prints_without_out(self):
        code, out, _ = self.run_cli(["versions", "--from-langfuse", "disk-cleanup"], fake(SAMPLE))
        self.assertEqual(code, 0)
        self.assertEqual(set(json.loads(out)), {"v1", "v2", "production"})

    def test_pl16_r1_errors_exit_2(self):
        code, _, err = self.run_cli(["versions", "--from-langfuse", "missing"], fake(SAMPLE))
        self.assertEqual(code, 2)
        self.assertIn("no prompt named 'missing'", err)


if __name__ == "__main__":
    unittest.main()
