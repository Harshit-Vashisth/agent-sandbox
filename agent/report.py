"""Structured execution report — returned after every run.

The assignment requires: "what was done, what failed, why, and what the agent
decided to do about it." These dataclasses are that contract, and they serialise
cleanly to JSON for the CLI.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class StepReport:
    id: str
    intent: str
    description: str
    status: str                 # 'ok' | 'failed' | 'skipped'
    result: object = None
    error: str | None = None
    decision: str | None = None  # what the agent decided to do about a failure
    api_calls: int = 0
    ms: int = 0
    synthesised: bool = False    # was the capability built during this run?


@dataclass
class ExecutionReport:
    instruction: str
    pattern: str
    status: str                 # 'ok' | 'partial' | 'failed'
    planned_by: str             # 'llm' | 'playbook'
    run_number: int
    steps: list = field(default_factory=list)
    api_calls: int = 0
    duration_ms: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    notes: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def summary_line(self) -> str:
        ok = sum(1 for s in self.steps if s.status == "ok")
        return (f"[{self.status.upper()}] {ok}/{len(self.steps)} steps · "
                f"{self.api_calls} API calls · {self.duration_ms} ms · "
                f"run #{self.run_number} of pattern (planned by {self.planned_by})")
