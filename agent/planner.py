"""Decomposes a natural-language instruction into ordered, executable steps.

Two paths, and choosing between them is itself a use of memory:

  - No proven playbook for this pattern yet -> full decomposition (reason about
    the operations, choose/name intents, order them).
  - A proven playbook exists -> the decomposition is already known, so we build
    the step skeleton (including learned prerequisites) and run a single, much
    shorter prompt that only fills in arguments.

Learned *prerequisites* from capability memory are inserted into the plan so a
failure discovered on an earlier run is pre-empted on later ones — that is where
the API-call count drops.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .llm import LLM
from .memory import CapabilityMemory, ExecutionMemory, normalise


@dataclass
class PlanResult:
    pattern: str
    steps: list                 # dicts: id, intent, description, args, depends_on, origin
    planned_by: str             # 'llm' | 'playbook'
    notes: list = field(default_factory=list)


_FULL_SYSTEM = """You decompose a natural-language instruction into an ordered \
list of atomic GitHub operations. Each operation is one platform action.

Output EXACTLY this JSON and nothing else:
{
  "pattern": "<short generalised template of the instruction, specifics replaced \
by placeholders>",
  "steps": [
    {"id": "s1", "intent": "<snake_case_operation>", "args": {..},
     "description": "<one line>", "depends_on": []}
  ]
}

Rules:
  - `intent` is the operation name (e.g. create_issue, add_labels_to_issue,
    create_label, comment_on_issue, list_issues, close_issue). Reuse the exact
    names in the KNOWN CAPABILITIES list when they fit, so past learning applies.
  - Put every concrete value the operation needs into `args`.
  - Only include steps the instruction actually requires. Do NOT add
    existence-check or prerequisite steps yourself — those come from memory.
  - `depends_on` lists ids of steps that must run first."""

_ARGS_SYSTEM = """You are given a FIXED, ordered sequence of GitHub operations \
that is already known to accomplish this kind of instruction (including any \
prerequisite steps). Do NOT add, remove, or reorder steps. For each step, fill \
in the `args` dict it needs, using the specific instruction and each step's \
description.

Output EXACTLY this JSON: {"steps": [{"id": "...", "args": {..}}, ...]}"""


class Planner:
    def __init__(self, llm: LLM, caps: CapabilityMemory, exe: ExecutionMemory):
        self.llm = llm
        self.caps = caps
        self.exe = exe

    def plan(self, instruction: str) -> PlanResult:
        pattern = normalise(instruction)
        playbook = self.exe.get_playbook(pattern)
        notes: list = []

        if playbook and playbook.get("success_count", 0) > 0:
            steps = self._plan_from_playbook(instruction, playbook, notes)
            return PlanResult(pattern, steps, "playbook", notes)

        steps, pattern = self._plan_full(instruction, pattern)
        steps = self._insert_prerequisites(steps, notes)  # first-time path; usually none
        return PlanResult(pattern, steps, "llm", notes)

    # ---- full decomposition (no playbook yet) ----
    def _plan_full(self, instruction: str, pattern: str):
        cat = self.caps.catalogue()
        cat_text = ("KNOWN CAPABILITIES:\n" +
                    ("\n".join(f"- {c['name']}: {c['description']}" for c in cat)
                     if cat else "(none yet — you may name new operations)"))
        out = self.llm.complete_json(
            _FULL_SYSTEM, f"{cat_text}\n\nInstruction: {instruction}")
        steps = _normalise_steps(out.get("steps", []))
        return steps, out.get("pattern", pattern)

    # ---- reuse a proven decomposition ----
    def _plan_from_playbook(self, instruction: str, playbook: dict, notes: list):
        # Rebuild the ordered intent skeleton from the playbook (minus stored
        # prerequisites) then re-derive fresh prerequisites from current memory.
        base = [{"id": s["id"], "intent": s["intent"],
                 "description": s.get("description", ""),
                 "depends_on": s.get("depends_on", [])}
                for s in playbook["plan"] if s.get("origin") != "prerequisite"]
        skeleton = self._insert_prereq_skeleton(base, notes)

        # One short call fills args for every step (including prerequisites), so
        # a prerequisite like create_label gets its own correct args.
        prompt = ("Ordered steps (fill args for each):\n" +
                  json.dumps([{"id": s["id"], "intent": s["intent"],
                               "description": s["description"]} for s in skeleton]) +
                  f"\n\nInstruction: {instruction}")
        out = self.llm.complete_json(_ARGS_SYSTEM, prompt)
        args_by_id = {s["id"]: s.get("args", {}) for s in out.get("steps", [])}
        for s in skeleton:
            s["args"] = args_by_id.get(s["id"], {})
        return skeleton

    # ---- prerequisite insertion ----
    def _insert_prereq_skeleton(self, steps: list, notes: list) -> list:
        """Insert learned prerequisite intents (args filled later by the LLM)."""
        present = {s["intent"] for s in steps}
        result: list = []
        counter = 0
        for step in steps:
            for prereq in self.caps.prerequisites_for(step["intent"]):
                if prereq in present:
                    continue
                counter += 1
                present.add(prereq)
                pre = {"id": f"pre{counter}", "intent": prereq,
                       "description": f"Prerequisite for {step['intent']} "
                                      f"(learned from a past failure)",
                       "args": {}, "depends_on": [], "origin": "prerequisite"}
                result.append(pre)
                step.setdefault("depends_on", []).append(pre["id"])
                notes.append(f"Pre-inserted prerequisite '{prereq}' before "
                             f"'{step['intent']}' (learned).")
            result.append(step)
        return _normalise_steps(result)

    def _insert_prerequisites(self, steps: list, notes: list) -> list:
        """Full-path insertion: prereqs share the parent's args. On the very
        first run of a pattern there are usually none; if a prerequisite was
        learned from another pattern, the executor's repair loop still corrects
        args at runtime."""
        present = {s["intent"] for s in steps}
        result: list = []
        counter = 0
        for step in steps:
            for prereq in self.caps.prerequisites_for(step["intent"]):
                if prereq in present:
                    continue
                counter += 1
                present.add(prereq)
                pre = {"id": f"pre{counter}", "intent": prereq,
                       "description": f"Prerequisite for {step['intent']} (learned)",
                       "args": dict(step.get("args", {})), "depends_on": [],
                       "origin": "prerequisite"}
                result.append(pre)
                step.setdefault("depends_on", []).append(pre["id"])
                notes.append(f"Inserted prerequisite '{prereq}' before "
                             f"'{step['intent']}' from learned constraint.")
            result.append(step)
        return _normalise_steps(result)


def _normalise_steps(steps: list) -> list:
    out = []
    for i, s in enumerate(steps, 1):
        out.append({
            "id": s.get("id") or f"s{i}",
            "intent": s["intent"],
            "description": s.get("description", ""),
            "args": s.get("args", {}) or {},
            "depends_on": s.get("depends_on", []) or [],
            "origin": s.get("origin", "planned"),
        })
    return out
