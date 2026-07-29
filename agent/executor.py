"""Executes a plan step by step against the live platform.

Responsibilities the assignment calls out:
  - use the platform's API to execute each step,
  - synthesise a capability at runtime when a step has no tool,
  - handle partial failure gracefully (no silent half-completions),
  - and — the learning core — when a step fails, diagnose the failure into a
    structured constraint, repair by running a prerequisite, and persist that
    knowledge so the planner pre-empts the same failure next time.
"""

from __future__ import annotations

import time

from .llm import LLM
from .memory import CapabilityMemory
from .platform import GitHubClient, run_capability
from .report import ExecutionReport, StepReport
from .synthesizer import Synthesizer

_DIAGNOSE_SYSTEM = """A GitHub API call failed. Diagnose it and decide the fix.

Output EXACTLY this JSON:
{
  "constraint": {"kind": "<validation|permission|ratelimit|prerequisite|not_found>",
                 "detail": "<one-line rule the agent should remember>"},
  "repair": {"needed": <bool>,
             "capability": "<snake_case op to run FIRST to unblock, or ''>",
             "description": "<what that op does>",
             "args": {..}},
  "retry_original": <bool>
}

Guidance: a 404/422 that means a referenced resource (label, milestone, \
assignee) does not exist is kind 'prerequisite' — set repair.needed true and \
name the capability that creates it. A permissions error is 'permission' with \
repair.needed false. Only request a repair that is a genuine precondition."""


class Executor:
    def __init__(self, llm: LLM, caps: CapabilityMemory, gh: GitHubClient,
                 synth: Synthesizer):
        self.llm = llm
        self.caps = caps
        self.gh = gh
        self.synth = synth

    def execute(self, plan, instruction: str) -> ExecutionReport:
        report = ExecutionReport(
            instruction=instruction, pattern=plan.pattern, status="ok",
            planned_by=plan.planned_by, run_number=0, notes=list(plan.notes))
        self.gh.reset_counter()
        failed_ids: set[str] = set()

        for step in plan.steps:
            sid = step["id"]
            if any(dep in failed_ids for dep in step.get("depends_on", [])):
                report.steps.append(StepReport(
                    id=sid, intent=step["intent"], description=step["description"],
                    status="skipped",
                    decision="Skipped because a step it depends on failed."))
                continue
            report.steps.append(self._run_step(step, failed_ids))

        report.api_calls = self.gh.call_count
        oks = sum(1 for s in report.steps if s.status == "ok")
        if oks == len(report.steps):
            report.status = "ok"
        elif oks == 0:
            report.status = "failed"
        else:
            report.status = "partial"
        return report

    # ------------------------------------------------------------------
    def _run_step(self, step: dict, failed_ids: set) -> StepReport:
        intent = step["intent"]
        args = step.get("args", {})
        sr = StepReport(id=step["id"], intent=intent, description=step["description"],
                        status="ok")
        started = time.time()
        calls_before = self.gh.call_count

        cap = self.caps.get(intent)
        newly = cap is None
        synth_sig = synth_desc = ""

        if newly:
            # Synthesis's test run IS the execution — do not run again.
            res = self._synthesise(intent, step, sr)
            synth_sig, synth_desc = res.signature, res.description
            code, ok, result = res.code, res.ok, res.result
            if not code:  # never compiled — nothing to run or repair
                sr.status = "failed"
                sr.error = res.error or _short(result)
                sr.decision = (f"Could not synthesise '{intent}' after "
                               f"{res.attempts} attempt(s).")
                failed_ids.add(step["id"])
                sr.ms = round((time.time() - started) * 1000)
                sr.api_calls = self.gh.call_count - calls_before
                return sr
        else:
            code = cap["code"]
            ok, result = self._run(code, args)

        if not ok:
            ok, result = self._repair_and_retry(intent, args, result, code, sr)

        if ok and newly:
            # Persist the capability that now works (first-try or post-repair).
            self.caps.register(intent, synth_sig, synth_desc, code)
            sr.decision = (sr.decision or
                           f"Synthesised '{intent}' at runtime and registered it "
                           f"for reuse.")

        sr.result = result
        sr.status = "ok" if ok else "failed"
        if not ok:
            sr.error = _short(result)
            sr.decision = sr.decision or "Reported failure; did not fabricate success."
            failed_ids.add(step["id"])

        sr.ms = round((time.time() - started) * 1000)
        sr.api_calls = self.gh.call_count - calls_before
        self.caps.record_use(intent, ok, sr.ms, sr.api_calls)
        return sr

    def _capability_code(self, intent: str):
        cap = self.caps.get(intent)
        return cap["code"] if cap else None

    def _synthesise(self, intent: str, step: dict, sr: StepReport):
        """Generate + test a capability. Returns the SynthResult; registration
        happens in _run_step once the capability is confirmed to work (possibly
        after a prerequisite repair)."""
        sr.synthesised = True
        constraints = [c["detail"] for c in self.caps.constraints_for(intent)]
        res = self.synth.synthesize(
            intent=intent, description=step["description"], args=step.get("args", {}),
            run_fn=lambda code: self._run(code, step.get("args", {})),
            known_constraints=constraints)
        if res.ok:
            sr.decision = (f"No capability for '{intent}'. Synthesised and tested "
                           f"one in {res.attempts} attempt(s).")
        else:
            sr.error = res.error
            sr.decision = (f"Synthesised '{intent}' but the API rejected it "
                           f"({res.attempts} attempt(s)); attempting repair.")
        return res

    def _repair_and_retry(self, intent: str, args: dict, error, code: str,
                          sr: StepReport):
        """One diagnose→repair→retry round. Persists what it learns."""
        try:
            diag = self.llm.complete_json(
                _DIAGNOSE_SYSTEM,
                f"Operation: {intent}\nArgs: {args}\nAPI error: {_short(error)}")
        except Exception:  # noqa: BLE001 - diagnosis is best-effort
            return False, error

        con = diag.get("constraint") or {}
        repair = diag.get("repair") or {}
        kind = con.get("kind", "validation")
        detail = con.get("detail", "unspecified")
        repair_name = (repair.get("capability") or "").strip() if repair.get("needed") else None

        # Persist the constraint (and the prerequisite link, if any) so the
        # planner and synthesiser use it next time.
        self.caps.add_constraint(intent, kind, detail, repair=repair_name)

        if not repair.get("needed") or not repair_name:
            sr.decision = f"Diagnosed: {detail}. No automatic repair available."
            return False, error

        # Ensure the repair capability exists, run it, then retry the original.
        repair_code = self._capability_code(repair_name)
        if repair_code is None:
            rres = self.synth.synthesize(
                intent=repair_name, description=repair.get("description", ""),
                args=repair.get("args", {}),
                run_fn=lambda c: self._run(c, repair.get("args", {})))
            if not rres.ok:
                sr.decision = (f"Diagnosed prerequisite '{repair_name}' but could "
                               f"not synthesise it: {_short(rres.result)}")
                return False, error
            self.caps.register(repair_name, rres.signature, rres.description, rres.code)
            repair_code = rres.code
        else:
            self._run(repair_code, repair.get("args", {}))

        ok, result = self._run(code, args)
        if ok:
            sr.decision = (f"Failed with: {detail}. Learned prerequisite "
                           f"'{repair_name}', ran it, and retried successfully. "
                           f"Future plans will include it automatically.")
        else:
            sr.decision = (f"Attempted repair via '{repair_name}' but retry still "
                           f"failed: {_short(result)}")
        return ok, result

    # ------------------------------------------------------------------
    def _run(self, code: str, args: dict):
        """Execute a capability against the live API. Returns (ok, result)."""
        try:
            out = run_capability(code, args, self.gh.request)
        except Exception as e:  # noqa: BLE001 - capability raised; treat as failure
            return False, {"error": repr(e)}
        if isinstance(out, dict) and "ok" in out:
            return bool(out["ok"]), out
        return True, {"ok": True, "data": out}


def _short(obj) -> str:
    s = repr(obj)
    return s if len(s) <= 300 else s[:300] + "…"
