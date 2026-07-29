"""SQLite-backed persistent store shared by both memory layers.

Memory is structured knowledge, not a log. The schema encodes *what the agent
knows*, split into two layers the assignment asks for:

  Execution memory  -> `executions`, `playbooks`
  Capability memory -> `capabilities`, `capability_stats`, `constraints`

Everything here survives process exit (the whole point: learning must persist
between demo runs).
"""

from __future__ import annotations

import sqlite3

SCHEMA = """
-- ------- CAPABILITY MEMORY: what the agent knows how to do -------
CREATE TABLE IF NOT EXISTS capabilities (
    name         TEXT PRIMARY KEY,
    signature    TEXT NOT NULL,      -- human description of args
    description  TEXT NOT NULL,
    code         TEXT NOT NULL,      -- the synthesised implementation
    source       TEXT NOT NULL,      -- 'synthesised' | 'builtin'
    created_at   TEXT DEFAULT (datetime('now')),
    updated_at   TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS capability_stats (
    name           TEXT PRIMARY KEY REFERENCES capabilities(name),
    success_count  INTEGER DEFAULT 0,
    failure_count  INTEGER DEFAULT 0,
    total_ms       INTEGER DEFAULT 0,
    total_api_calls INTEGER DEFAULT 0,
    last_used_at   TEXT
);

-- Runtime-discovered facts about a capability: rate limits, permission
-- boundaries, field-validation rules, and repairs that let the planner avoid
-- a failure it hit before.
CREATE TABLE IF NOT EXISTS constraints (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    capability     TEXT NOT NULL,
    kind           TEXT NOT NULL,   -- 'validation' | 'permission' | 'ratelimit'
                                    -- | 'prerequisite' | 'not_found'
    detail         TEXT NOT NULL,   -- human-readable rule
    repair         TEXT,            -- name of a capability to run first, if any
    discovered_at  TEXT DEFAULT (datetime('now')),
    UNIQUE(capability, detail)
);

-- ------- EXECUTION MEMORY: what the agent has done before -------
CREATE TABLE IF NOT EXISTS executions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    instruction  TEXT NOT NULL,
    pattern      TEXT NOT NULL,      -- generalised template key
    plan_json    TEXT NOT NULL,
    status       TEXT NOT NULL,      -- 'ok' | 'partial' | 'failed'
    steps_total  INTEGER,
    steps_ok     INTEGER,
    steps_failed INTEGER,
    api_calls    INTEGER,            -- real GitHub calls this run
    planned_by   TEXT,               -- 'llm' | 'playbook'
    duration_ms  INTEGER,
    tokens_in    INTEGER DEFAULT 0,
    tokens_out   INTEGER DEFAULT 0,
    created_at   TEXT DEFAULT (datetime('now'))
);

-- The proven decomposition for a pattern. Reusing it lets the agent skip the
-- planning LLM call and pre-insert prerequisite steps it learned the hard way.
CREATE TABLE IF NOT EXISTS playbooks (
    pattern         TEXT PRIMARY KEY,
    plan_json       TEXT NOT NULL,   -- ordered intents + learned prerequisites
    best_api_calls  INTEGER,
    best_duration_ms INTEGER,
    run_count       INTEGER DEFAULT 0,
    success_count   INTEGER DEFAULT 0,
    updated_at      TEXT DEFAULT (datetime('now'))
);
"""


class Store:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
