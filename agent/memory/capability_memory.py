"""Capability memory: what the agent knows how to do, and how well.

Beyond storing synthesised code, this layer accumulates *structured knowledge*
that changes future behaviour:

  - per-operation success/failure rates and latency,
  - runtime-discovered constraints (validation rules, permission boundaries,
    rate limits), and
  - repairs: a constraint of kind 'prerequisite' names another capability the
    planner should run first, so a failure hit once is not hit again.
"""

from __future__ import annotations

import json

from .store import Store


class CapabilityMemory:
    def __init__(self, store: Store):
        self.s = store

    # ---- capabilities ----
    def get(self, name: str) -> dict | None:
        row = self.s.conn.execute(
            "SELECT * FROM capabilities WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None

    def names(self) -> list[str]:
        rows = self.s.conn.execute("SELECT name FROM capabilities ORDER BY name")
        return [r["name"] for r in rows]

    def catalogue(self) -> list[dict]:
        """Compact view the planner sees: name, description, success rate."""
        rows = self.s.conn.execute("""
            SELECT c.name, c.description, c.signature,
                   COALESCE(st.success_count,0) AS ok,
                   COALESCE(st.failure_count,0) AS fail
            FROM capabilities c LEFT JOIN capability_stats st ON st.name = c.name
            ORDER BY c.name
        """)
        return [dict(r) for r in rows]

    def register(self, name: str, signature: str, description: str,
                 code: str, source: str = "synthesised") -> None:
        self.s.conn.execute("""
            INSERT INTO capabilities(name, signature, description, code, source)
            VALUES(?,?,?,?,?)
            ON CONFLICT(name) DO UPDATE SET
                signature=excluded.signature, description=excluded.description,
                code=excluded.code, updated_at=datetime('now')
        """, (name, signature, description, code, source))
        self.s.conn.execute(
            "INSERT OR IGNORE INTO capability_stats(name) VALUES(?)", (name,))
        self.s.conn.commit()

    # ---- stats ----
    def record_use(self, name: str, ok: bool, ms: int, api_calls: int) -> None:
        self.s.conn.execute("INSERT OR IGNORE INTO capability_stats(name) VALUES(?)", (name,))
        self.s.conn.execute("""
            UPDATE capability_stats SET
                success_count = success_count + ?,
                failure_count = failure_count + ?,
                total_ms = total_ms + ?,
                total_api_calls = total_api_calls + ?,
                last_used_at = datetime('now')
            WHERE name = ?
        """, (1 if ok else 0, 0 if ok else 1, ms, api_calls, name))
        self.s.conn.commit()

    def success_rate(self, name: str) -> float | None:
        row = self.s.conn.execute(
            "SELECT success_count, failure_count FROM capability_stats WHERE name=?",
            (name,)).fetchone()
        if not row:
            return None
        total = row["success_count"] + row["failure_count"]
        return row["success_count"] / total if total else None

    # ---- constraints ----
    def add_constraint(self, capability: str, kind: str, detail: str,
                       repair: str | None = None) -> None:
        self.s.conn.execute("""
            INSERT OR IGNORE INTO constraints(capability, kind, detail, repair)
            VALUES(?,?,?,?)
        """, (capability, kind, detail, repair))
        self.s.conn.commit()

    def constraints_for(self, name: str) -> list[dict]:
        rows = self.s.conn.execute(
            "SELECT kind, detail, repair FROM constraints WHERE capability=?", (name,))
        return [dict(r) for r in rows]

    def prerequisites_for(self, name: str) -> list[str]:
        """Capabilities the planner should schedule *before* `name`."""
        rows = self.s.conn.execute(
            "SELECT repair FROM constraints WHERE capability=? AND kind='prerequisite' "
            "AND repair IS NOT NULL", (name,))
        return [r["repair"] for r in rows]

    # ---- before/after snapshot (for the walkthrough) ----
    def snapshot(self) -> dict:
        caps = {c["name"]: {"source": c["source"],
                            "success_rate": self.success_rate(c["name"])}
                for c in (dict(r) for r in
                          self.s.conn.execute("SELECT name, source FROM capabilities"))}
        cons = [dict(r) for r in self.s.conn.execute(
            "SELECT capability, kind, detail, repair FROM constraints")]
        return {"capabilities": caps, "constraints": cons}
