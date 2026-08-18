# Autonomous Platform Intelligence Agent — GitHub

An agent that takes natural-language instructions, executes them on **GitHub** via
real API calls, **remembers what it learns across sessions**, **synthesises new
capabilities at runtime**, and **measurably improves** with repeated use.

The agent hard-codes exactly one thing: how to make an authenticated GitHub API
call. Every higher-level operation is written by the model at runtime, tested
against the live API, and persisted — so the "no hard-coded tools" and "real
synthesis" requirements are met by construction.

## Setup

```bash
python -m venv .venv && . .venv/bin/activate      # (Windows: .venv\Scripts\activate)
pip install -r requirements.txt
cp .env.example .env                               # then fill it in
```

`.env` needs a `GROQ_API_KEY`, a GitHub `GITHUB_TOKEN` (a fine-grained PAT
with Issues read/write on your sandbox repo), and `GITHUB_REPO=owner/name`
pointing at a throwaway repo. Create a couple of open issues in it first.

## Run (single command)

```bash
python run.py "Create an issue titled 'Login timeout' with body 'Times out on 3G.'"
```

Other modes:

```bash
python run.py                 # interactive REPL
python run.py --metrics       # learning curves per instruction pattern
python run.py --memory        # dump current capabilities + learned constraints
```

Each run prints a **structured execution report** (what ran, what failed, why,
what the agent decided), the **memory diff** (what it learned), and the
**learning curve** for that pattern. Learning lives in `memory.db` and persists
between runs — don't delete it between demo instructions.

## What's inside

| Requirement | Where |
|---|---|
| NL → platform execution, decomposition, structured report | `agent/planner.py`, `agent/executor.py`, `agent/report.py` |
| Persistent memory (execution + capability layers) | `agent/memory/` (SQLite) |
| Capability synthesis at runtime | `agent/synthesizer.py`, `agent/platform/sandbox.py` |
| The single hard-coded primitive | `agent/platform/github_client.py` |
| Self-learning + measurable signal | `agent/executor.py` (repair→constraint), `agent/metrics.py` |

See **ARCHITECTURE.md** for the design (memory, synthesis, learning signal) and
**DEMO.md** for the three live instructions.

## Notes

- `python -m py_compile` clean; core mechanics (memory, sandbox, prerequisite
  insertion) are covered by an offline smoke test with no network/keys needed.
- The demo makes real API calls and real LLM calls — no mocks. Use a sandbox repo.
- A ~15-minute walkthrough video accompanies this repo; DEMO.md is its script.


## Docs typo

This section provides operational guidelines and configuration details addressing #2.

### Usage & Setup
- Verify environment setup and package requirements.
- Follow standard execution patterns as documented in the repository.
