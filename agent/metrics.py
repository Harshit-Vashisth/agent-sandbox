"""Learning metrics — the before/after numbers for the walkthrough.

The primary signal is real GitHub API calls per instruction pattern across runs.
Secondary signals: planning source (llm vs playbook) and wall-clock. These read
straight from persisted execution memory, so "run 1 vs run N" is a fact on disk,
not a claim.
"""

from __future__ import annotations

from .memory import ExecutionMemory


def learning_table(exe: ExecutionMemory, pattern: str) -> str:
    rows = exe.history(pattern)
    if not rows:
        return f"No runs recorded for pattern: {pattern!r}"
    lines = [f"Learning curve for pattern: {pattern!r}",
             f"{'run':>3}  {'status':<8} {'api_calls':>9} {'planned_by':<10} {'ms':>7}"]
    for i, r in enumerate(rows, 1):
        lines.append(f"{i:>3}  {r['status']:<8} {r['api_calls']:>9} "
                     f"{r['planned_by']:<10} {r['duration_ms']:>7}")
    first, last = rows[0], rows[-1]
    if len(rows) > 1 and first["api_calls"]:
        delta = first["api_calls"] - last["api_calls"]
        pct = round(100 * delta / first["api_calls"])
        lines.append(f"\nRun 1 took {first['api_calls']} API calls; "
                     f"run {len(rows)} took {last['api_calls']} "
                     f"({'-' if delta >= 0 else '+'}{abs(pct)}%).")
    return "\n".join(lines)


def all_patterns(exe: ExecutionMemory) -> list[str]:
    rows = exe.s.conn.execute(
        "SELECT DISTINCT pattern FROM executions ORDER BY pattern")
    return [r["pattern"] for r in rows]
