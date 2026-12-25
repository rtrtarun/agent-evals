"""S17 platform status: evalservice/features.json must agree with the platform spec.

features.json is what the Status screen shows. Its ids, names and milestones come from
the traceability table in docs/platform-spec.md section 13, and each spec link must
point at a real heading. Standard library only, so it runs without the service.
"""
import json
import re
import unittest

from .helpers import ROOT

SPEC = ROOT / "docs" / "platform-spec.md"
FEATURES = ROOT / "evalservice" / "features.json"
STATUSES = {"built", "in progress", "design"}
ROW = re.compile(r"^\| (PL\d+) \| ([^|]+?) \| (M\d(?:–M\d)?) \|", re.MULTILINE)


def github_anchor(heading):
    """The id GitHub gives a Markdown heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


class FeaturesMatchTheSpec(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SPEC.read_text(encoding="utf-8")
        cls.features = json.loads(FEATURES.read_text(encoding="utf-8"))["features"]

    def test_ids_names_and_milestones_equal_the_traceability_table(self):
        table = {m[1]: (m[2], m[3]) for m in ROW.finditer(self.text.split("## 13. Traceability")[1])}
        self.assertEqual(len(table), 30)
        listed = {f["id"]: (f["name"], f["milestone"]) for f in self.features}
        self.assertEqual(listed, table)
        self.assertEqual([f["id"] for f in self.features], [f"PL{n}" for n in range(1, 31)])

    def test_statuses_are_known_and_later_milestones_are_not_built(self):
        started = ("M1", "M2", "M3")  # the milestones built or being built
        early = {"PL5": "D18: M3.0 builds the job table and a one-attempt worker"}
        for feature in self.features:
            self.assertIn(feature["status"], STATUSES, feature["id"])
            if feature["id"] in early:
                self.assertIn(feature["status"], ("design", "in progress"), early[feature["id"]])
            elif not feature["milestone"].startswith(started):
                self.assertEqual(feature["status"], "design", feature["id"])

    def test_every_spec_link_points_at_a_heading(self):
        anchors = {github_anchor(h) for h in re.findall(r"^#{2,4} (.+)$", self.text, re.MULTILINE)}
        for feature in self.features:
            path, _, anchor = feature["spec"].partition("#")
            self.assertEqual(path, "docs/platform-spec.md", feature["id"])
            self.assertIn(anchor, anchors, feature["id"])


if __name__ == "__main__":
    unittest.main()
