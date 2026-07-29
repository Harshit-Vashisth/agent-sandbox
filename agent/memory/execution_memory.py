"""Execution memory: what the agent has done before, and the proven way to do it.

Two roles:

  - `executions` is the audit trail (instruction, decomposition, outcome, cost,
    timing) used to compute the before/after learning numbers.
  - `playbooks` is the *actively used* knowledge: for a generalised instruction
    pattern it stores the decomposition that worked best (fewest API calls),
    including prerequisite steps the agent learned to insert. When a similar
    instruction arrives, the planner reuses the playbook and skips the planning
    LLM call entirely.
"""

from __future__ import annotations

import json
import re

from .store import Store

_QUOTED = re.compile(r'"[^"]*"|\'[^\']*\'')
_NUM = re.compile(r"#?\d+")
_WS = re.compile(r"\s+")


def normalise(instruction: str) -> str:
    """Collapse an instruction to a pattern key by stripping the specifics
    (quoted strings, numbers). "add label 'bug' to issue #12" and
    "add label 'urgent' to issue #4" map to the same pattern."""
    s = instruction.lower().strip()
    s = _QUOTED.sub("<v>", s)
    s = _NUM.sub("<n>", s)
    s = _WS.sub(" ", s)
    return s


class ExecutionMemory:
    def __init__(self, store: Store):
        self.s = store

    def record(self, instruction: str, pattern: str, plan: list,
               status: str, steps_total: int, steps_ok: int, steps_failed: int,
               api_calls: int, planned_by: str, duration_ms: int,
               tokens_in: int, tokens_out: int) -> None:
        self.s.conn.execute("""
            INSERT INTO executions(instruction, pattern, plan_json, status,
                steps_total, steps_ok, steps_failed, api_calls, planned_by,
                duration_ms, tokens_in, tokens_out)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """, (instruction, pattern, json.dumps(plan), status, steps_total,
              steps_ok, steps_failed, api_calls, planned_by, duration_ms,
              tokens_in, tokens_out))
        self.s.conn.commit()

    def run_number(self, pattern: str) -> int:
        row = self.s.conn.execute(
            "SELECT COUNT(*) AS n FROM executions WHERE pattern=?", (pattern,)).fetchone()
        return row["n"] + 1

    def history(self, pattern: str) -> list[dict]:
        rows = self.s.conn.execute("""
            SELECT id, status, api_calls, planned_by, duration_ms, created_at
            FROM executions WHERE pattern=? ORDER BY id
        """, (pattern,))
        return [dict(r) for r in rows]

    # ---- playbooks ----
    def get_playbook(self, pattern: str) -> dict | None:
        row = self.s.conn.execute(
            "SELECT * FROM playbooks WHERE pattern=?", (pattern,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["plan"] = json.loads(d["plan_json"])
        return d

    def upsert_playbook(self, pattern: str, plan: list, api_calls: int,
                        duration_ms: int, ok: bool) -> None:
        existing = self.get_playbook(pattern)
        if existing is None:
            self.s.conn.execute("""
                INSERT INTO playbooks(pattern, plan_json, best_api_calls,
                    best_duration_ms, run_count, success_count)
                VALUES(?,?,?,?,1,?)
            """, (pattern, json.dumps(plan), api_calls, duration_ms, 1 if ok else 0))
        else:
            # Keep the plan that achieved the fewest API calls on a success.
            better = ok and api_calls <= (existing["best_api_calls"] or 1 << 30)
            self.s.conn.execute("""
                UPDATE playbooks SET
                    plan_json = CASE WHEN ? THEN ? ELSE plan_json END,
                    best_api_calls = MIN(best_api_calls, ?),
                    best_duration_ms = MIN(best_duration_ms, ?),
                    run_count = run_count + 1,
                    success_count = success_count + ?,
                    updated_at = datetime('now')
                WHERE pattern = ?
            """, (better, json.dumps(plan), api_calls, duration_ms,
                  1 if ok else 0, pattern))
        self.s.conn.commit()

    def snapshot(self) -> dict:
        pbs = [dict(r) for r in self.s.conn.execute(
            "SELECT pattern, best_api_calls, run_count, success_count FROM playbooks")]
        return {"playbooks": pbs}
