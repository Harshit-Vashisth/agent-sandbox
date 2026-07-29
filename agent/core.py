"""AgentCore wires the pieces together and owns the run lifecycle:

    instruction -> plan -> execute -> record -> update playbook -> report

It also captures the capability-memory snapshot before and after each run so the
walkthrough can show concretely what changed and why.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .config import Config
from .executor import Executor
from .llm import LLM
from .memory import CapabilityMemory, ExecutionMemory, Store
from .planner import Planner
from .platform import GitHubClient
from .report import ExecutionReport
from .synthesizer import Synthesizer


@dataclass
class RunOutcome:
    report: ExecutionReport
    memory_before: dict
    memory_after: dict


class AgentCore:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.store = Store(cfg.db_path)
        self.caps = CapabilityMemory(self.store)
        self.exe = ExecutionMemory(self.store)
        self.llm = LLM(cfg.groq_api_key, cfg.model)
        self.gh = GitHubClient(cfg.github_token, cfg.github_repo)
        self.synth = Synthesizer(self.llm)
        self.planner = Planner(self.llm, self.caps, self.exe)
        self.executor = Executor(self.llm, self.caps, self.gh, self.synth)

    def close(self) -> None:
        self.store.close()

    def run(self, instruction: str) -> RunOutcome:
        before = self.caps.snapshot()
        tok_in0, tok_out0 = self.llm.usage.tokens_in, self.llm.usage.tokens_out
        started = time.time()

        plan = self.planner.plan(instruction)
        run_number = self.exe.run_number(plan.pattern)

        report = self.executor.execute(plan, instruction)
        report.run_number = run_number
        report.duration_ms = round((time.time() - started) * 1000)
        report.tokens_in = self.llm.usage.tokens_in - tok_in0
        report.tokens_out = self.llm.usage.tokens_out - tok_out0

        steps_ok = sum(1 for s in report.steps if s.status == "ok")
        steps_failed = sum(1 for s in report.steps if s.status == "failed")
        self.exe.record(
            instruction=instruction, pattern=plan.pattern, plan=plan.steps,
            status=report.status, steps_total=len(report.steps), steps_ok=steps_ok,
            steps_failed=steps_failed, api_calls=report.api_calls,
            planned_by=report.planned_by, duration_ms=report.duration_ms,
            tokens_in=report.tokens_in, tokens_out=report.tokens_out)

        # A run that fully or partially succeeded becomes the proven playbook for
        # its pattern — including the prerequisite steps memory inserted.
        if report.status in ("ok", "partial"):
            self.exe.upsert_playbook(
                plan.pattern, plan.steps, report.api_calls, report.duration_ms,
                ok=(report.status == "ok"))

        after = self.caps.snapshot()
        return RunOutcome(report=report, memory_before=before, memory_after=after)
