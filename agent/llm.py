"""Thin wrapper over the Groq SDK.

Everything model-facing goes through here so token usage can be accounted for
(cost is one of the metrics the assignment asks memory to track). Default model
is Qwen3.6 27B on Groq; provider-swappable via AGENT_MODEL.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from groq import Groq

_FENCE = re.compile(r"```(?:json|python)?\s*(.*?)```", re.DOTALL)
# Reasoning models sometimes inline their chain of thought instead of returning
# it in the separate `reasoning` field. Strip it so downstream parsing is clean.
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    calls: int = 0

    def add(self, other: "Usage") -> None:
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.calls += other.calls


@dataclass
class LLM:
    api_key: str
    model: str = "qwen/qwen3.6-27b"
    usage: Usage = field(default_factory=Usage)
    _client: Groq = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._client = Groq(api_key=self.api_key)

    def complete(self, system: str, user: str, max_tokens: int = 4000) -> str:
        resp = self._client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            temperature=0.6,
            max_completion_tokens=max_tokens,
            top_p=0.95,
            reasoning_effort="default",
        )
        u = resp.usage
        self.usage.add(Usage(u.prompt_tokens, u.completion_tokens, 1))
        return _THINK.sub("", resp.choices[0].message.content or "").strip()

    def complete_json(self, system: str, user: str, max_tokens: int = 4000) -> dict:
        text = self.complete(system, user, max_tokens)
        return _extract_json(text)


def _extract_json(text: str) -> dict:
    """Tolerantly pull a JSON object out of a model response."""
    m = _FENCE.search(text)
    candidate = m.group(1) if m else text
    candidate = candidate.strip()
    # Fall back to the first {...} span if there is surrounding prose.
    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end != -1:
            candidate = candidate[start:end + 1]
    return json.loads(candidate)
