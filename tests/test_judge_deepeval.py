"""A6 DeepEval adapter against the real DeepEval code, with a fake model: no network.

Skipped unless DeepEval is installed (pip install -r requirements-judge.txt).
"""
import importlib.util
import unittest

from evalsuite.judge import DeepEvalJudge

HAS_DEEPEVAL = importlib.util.find_spec("deepeval") is not None
ITEM = {"request": "Which disks are underused?",
        "inventory": ["disk-101: 500 GB total, 50 GB used, $50/month, unattached, dev"],
        "response": "disk-101 is underused.", "tool_calls": []}


def fake_model(reply):
    from deepeval.models import DeepEvalBaseLLM

    class Fake(DeepEvalBaseLLM):
        def __init__(self):
            self.prompts = []
            super().__init__("fake-judge")

        def load_model(self):
            return self

        def generate(self, prompt, schema=None):
            self.prompts.append(prompt)
            return reply

        async def a_generate(self, prompt, schema=None):
            return self.generate(prompt, schema)

        def get_model_name(self):
            return "fake-judge"

    return Fake()


@unittest.skipUnless(HAS_DEEPEVAL, "DeepEval is not installed")
class DeepEvalAdapter(unittest.TestCase):
    def test_score_and_reason_come_from_geval(self):
        model = fake_model('{"score": 8, "reason": "Grounded and gives a next step."}')
        score, reason = DeepEvalJudge("anthropic", llm=model).score(ITEM)
        self.assertAlmostEqual(score, 0.8)
        self.assertEqual(reason, "Grounded and gives a next step.")

    def test_the_judge_sees_inventory_response_and_tool_calls(self):
        model = fake_model('{"score": 5, "reason": "ok"}')
        DeepEvalJudge("anthropic", llm=model).score(ITEM)
        prompt = model.prompts[-1]
        for text in ("disk-101: 500 GB total", "disk-101 is underused.", "Tool calls:"):
            self.assertIn(text, prompt)


if __name__ == "__main__":
    unittest.main()
