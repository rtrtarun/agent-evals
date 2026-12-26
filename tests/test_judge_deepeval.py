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

    def test_m4_1_a_tenant_key_is_given_to_the_model_not_read_from_the_environment(self):
        from unittest import mock

        from evalsuite import api
        from evalsuite.judge.deepeval_judge import make_model
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "sk-from-env-" + "e" * 20}):
            llm = make_model("anthropic", "claude-opus-5-6", "sk-tenant-" + "t" * 20)
        self.assertEqual(llm.api_key.get_secret_value(), "sk-tenant-" + "t" * 20)
        judge = api.make_judge("anthropic", api_key="sk-tenant-" + "t" * 20)
        self.assertEqual((judge.provider, judge.model), ("anthropic", "claude-opus-5-6"))

    def test_pl15_r3_the_configured_price_reaches_deepeval_and_usage_is_reported(self):
        from evalsuite import api
        from evalsuite.judge.deepeval_judge import make_model
        llm = make_model("anthropic", "claude-opus-5-6", "sk-tenant-" + "t" * 20,
                         {"input": 4.0, "output": 20.0})
        self.assertAlmostEqual(float(llm.calculate_cost(1000, 200)), 0.008)
        judge = DeepEvalJudge("anthropic", llm=fake_model('{"score": 7, "reason": "ok"}'))
        self.assertIsNone(api.judge_usage(judge))
        judge.score(ITEM)
        self.assertIsNone(api.judge_usage(judge)["cost_usd"], "no price given: no cost")


if __name__ == "__main__":
    unittest.main()
