"""DeepEval GEval as the J1 judge, with Claude, OpenAI or a local Ollama model.

Optional: pip install -r requirements-judge.txt. DeepEval is imported only on the
first cache miss, so replaying cached results needs neither the package nor a key.
"""
import os

from .base import NAME, THRESHOLD, JudgeError
from .criteria import GENERAL as STEPS

# openai: DeepEval 4.3.7's own default. ollama: no sensible default, so it must be named.
DEFAULT_MODELS = {"anthropic": "claude-opus-5-6", "openai": "gpt-5.4", "ollama": None}

def make_model(provider, name, api_key=None, price=None, base_url=None):
    """price, if given, is {"input": USD, "output": USD} per million tokens. DeepEval knows
    no price for newer Claude models; without one it reports tokens but no cost. base_url
    is an Ollama server's address (the service's tenant integration); None is the local one."""
    os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")  # nothing leaves but the judge call
    try:
        from deepeval import models
    except ImportError as error:
        raise JudgeError("the model judge needs DeepEval: "
                         "pip install -r requirements-judge.txt") from error
    try:
        key = {"api_key": api_key} if api_key else {}   # else the provider's env variable
        if provider == "anthropic":
            if price:
                key.update(cost_per_input_token=price["input"] / 1e6,
                           cost_per_output_token=price["output"] / 1e6)
            return models.AnthropicModel(model=name, **key)
        if provider == "openai":
            return models.OpenAIModel(model=name, **key)
        return models.OllamaModel(model=name, **({"base_url": base_url} if base_url else {}))
    except Exception as error:  # DeepEval raises several types for bad settings
        raise JudgeError(f"cannot set up the {provider} judge: {error}") from error


class DeepEvalJudge:
    def __init__(self, provider, model=None, llm=None, api_key=None, price=None, base_url=None):
        if provider not in DEFAULT_MODELS:
            raise JudgeError(f"unknown judge provider {provider!r}")
        self.provider = provider
        self.model = model or DEFAULT_MODELS[provider]
        if not self.model:
            raise JudgeError(f"--judge {provider} needs --judge-model, for example llama3.1")
        self._llm, self._metrics, self._api_key, self._price = llm, {}, api_key, price
        self._base_url = base_url
        self.usage = None   # after each score: cost_usd (None if unpriced) and tokens (PL15)

    def _metric(self, steps):
        """One GEval per set of steps: the J1 rubric, or a candidate's (PL14.R4)."""
        key = tuple(steps)
        if key not in self._metrics:
            self._llm = self._llm or make_model(self.provider, self.model, self._api_key,
                                                self._price, self._base_url)
            from deepeval.metrics import GEval
            from deepeval.test_case import SingleTurnParams as P
            self._metrics[key] = GEval(name=NAME, evaluation_steps=list(steps), model=self._llm,
                                       evaluation_params=[P.INPUT, P.ACTUAL_OUTPUT, P.CONTEXT],
                                       threshold=THRESHOLD, async_mode=False)
        return self._metrics[key]

    def score(self, item, steps=None):
        """(score, reason) for one judge input, by `steps` (default: the J1 rubric)."""
        metric = self._metric(steps or STEPS)
        from deepeval.test_case import LLMTestCase
        output = item["response"] + "\n\nTool calls:\n" + ("\n".join(item["tool_calls"]) or "none")
        case = LLMTestCase(input=item["request"], actual_output=output, context=item["inventory"])
        try:
            metric.measure(case, _show_indicator=False)
        except Exception as error:  # network, auth, rate limit or an unparseable reply
            raise JudgeError(f"{self.provider} judge call failed: "
                             f"{type(error).__name__}: {error}") from error
        cost = metric.evaluation_cost
        self.usage = {"cost_usd": None if cost is None or not self._price else float(cost),
                      "input_tokens": getattr(metric, "input_tokens", None),
                      "output_tokens": getattr(metric, "output_tokens", None)}
        return float(metric.score), metric.reason
