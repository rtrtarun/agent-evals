"""PL27 Claude Code plugin: manifests, skill and the MCP server that the plugin starts."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from evalsuite import mcp

from .helpers import ROOT

PLUGIN_DIR = ROOT / ".claude-plugin"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def frontmatter(text):
    lines = text.splitlines()
    end = lines.index("---", 1)
    return dict(line.split(": ", 1) for line in lines[1:end])


class Manifests(unittest.TestCase):
    def test_plugin_version_is_the_mcp_server_version(self):
        plugin = load(PLUGIN_DIR / "plugin.json")
        self.assertEqual(plugin["name"], "agent-evals")
        self.assertEqual(plugin["version"], mcp.SERVER_INFO["version"])
        self.assertEqual(plugin["license"], "MIT")
        self.assertTrue((ROOT / plugin["icon"]).is_file())

    def test_the_marketplace_lists_the_plugin_at_the_repository_root(self):
        market = load(PLUGIN_DIR / "marketplace.json")
        self.assertEqual([p["name"] for p in market["plugins"]], ["agent-evals"])
        self.assertEqual(market["plugins"][0]["source"], "./")
        self.assertIn("name", market["owner"])

    def test_the_mcp_entry_starts_a_file_in_the_plugin(self):
        # Inline in plugin.json: a root .mcp.json would also load as project config.
        self.assertFalse((ROOT / ".mcp.json").exists())
        server = load(PLUGIN_DIR / "plugin.json")["mcpServers"]["agent-evals"]
        self.assertEqual(server["command"], "python3")
        script = server["args"][0].replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT))
        self.assertTrue(os.path.isfile(script))

    def test_the_skill_has_a_name_and_a_description(self):
        meta = frontmatter((ROOT / "skills" / "grade-agent-runs" / "SKILL.md")
                           .read_text(encoding="utf-8"))
        self.assertEqual(meta["name"], "grade-agent-runs")
        self.assertTrue(meta["description"])


class PluginServer(unittest.TestCase):
    def test_the_plugin_server_answers_from_another_folder(self):
        # The project folder holds its own evalsuite package. The plugin must not load it.
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": mcp.PROTOCOL_VERSIONS[0], "capabilities": {},
                             "clientInfo": {"name": "test", "version": "0"}}},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        stdin = "".join(json.dumps(m) + "\n" for m in lines)
        with tempfile.TemporaryDirectory() as project:
            os.mkdir(os.path.join(project, "evalsuite"))
            with open(os.path.join(project, "evalsuite", "__init__.py"), "w",
                      encoding="utf-8") as stub:
                stub.write("raise ImportError('the project package was loaded')\n")
            done = subprocess.run(
                [sys.executable, str(ROOT / "plugin" / "mcp_server.py")], input=stdin,
                capture_output=True, text=True, encoding="utf-8", cwd=project,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual(replies[0]["result"]["serverInfo"], mcp.SERVER_INFO)
        self.assertEqual([t["name"] for t in replies[1]["result"]["tools"]],
                         [t["name"] for t in mcp.TOOLS])


if __name__ == "__main__":
    unittest.main()
