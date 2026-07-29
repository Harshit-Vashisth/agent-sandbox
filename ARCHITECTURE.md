# Architecture

**Platform:** GitHub (issues, labels, comments, milestones — real REST API).
**LLM:** Qwen3.6 27B on Groq, provider-swappable via `AGENT_MODEL`.

The agent knows exactly **one** thing at design time: how to make an
authenticated GitHub API call (`agent/platform/github_client.py`). Every
higher-level operation is synthesised at runtime and remembered.

```
instruction ─▶ Planner ─▶ Executor ─▶ report
                 │           │
            (playbook +  (synthesise-on-miss,
             prereqs)     diagnose-repair-retry)
                 └────── SQLite memory ──────┘
```

## 1. What does the memory system store, and why structured that way?

Two SQLite-backed layers (`memory.db`), because retrieval alone isn't knowledge —
the agent must *act differently* on what it stored.

**Execution memory** (`executions`, `playbooks`). `executions` is the audit trail:
instruction, the generalised **pattern** (`add label <v> to issue <n>`), the
decomposition, per-run status, real API-call count, planning source, timing, and
tokens. `playbooks` is the *actively used* distillation: for each pattern, the
decomposition that worked with the fewest API calls — including prerequisite
steps learned from failures. When a similar instruction returns, the planner
reuses the playbook and runs a short argument-only prompt instead of full
decomposition.

**Capability memory** (`capabilities`, `capability_stats`, `constraints`).
`capabilities` holds the synthesised code keyed by intent name. `capability_stats`
tracks success/failure counts, latency, and API-calls per operation. `constraints`
is the structured knowledge extracted from *failures*: validation rules,
permission boundaries, rate limits — and, crucially, `prerequisite` constraints
that name a repair capability to run first. This is what turns a one-time failure
into a permanent behavioural change.

I structured it as normalised tables (not a vector store of past prompts) so the
knowledge is *queryable and applied deterministically*: "does intent X have a
prerequisite?" is a SQL lookup the planner runs on every plan, not a fuzzy
similarity match.

## 2. How does capability synthesis work?

When the executor reaches a step whose intent has no registered capability, the
synthesiser (`agent/synthesizer.py`): (1) reasons about the operation, (2) writes
a Python `capability(args, github_request)` on top of the single primitive,
(3) **tests it by running it against the live API**, and (4) if the API rejects
it, feeds the error back and regenerates — up to N attempts. The code runs in a
restricted sandbox (`platform/sandbox.py`: allow-listed builtins, no imports, no
network except the bound `github_request`). On success the code is persisted to
capability memory under the planner's intent name, so it is never synthesised
again. Known constraints for that intent are injected into the synthesis prompt,
so synthesis itself improves as the agent learns the platform.

## 3. Learning signal — run N vs run 1

**Primary, measured signal: real GitHub API calls per pattern** (read live from
`executions` — see `python run.py --metrics`). It drops for two concrete reasons:

- **Failure→prerequisite learning.** Run 1 hits a real failure (e.g. adding a
  label that doesn't exist → 404/422). The executor diagnoses it into a
  `prerequisite` constraint ("create the label first" → `create_label`), repairs
  in-flight, and persists it. On run N the *planner* reads that constraint and
  inserts `create_label` **before** `add_labels_to_issue` proactively — so the
  failed call and its retry never happen. Fewer API calls, lower failure rate.
- **No re-synthesis.** Capabilities tested on run 1 are reused on run N with no
  test calls.

Secondary signals: planning switches from `llm` to `playbook` (shorter prompt →
fewer tokens, lower latency), both recorded per run. So run 1 might take *4 API
calls, planned by LLM, with 1 failed step*; run 5 takes *2 API calls, planned by
playbook, 0 failures* — and the numbers are on disk, not asserted.

## What I'd build next (ran-out-of-time honesty)

- **Rollback.** Capabilities return enough to invert most actions; I'd record an
  inverse per successful step and expose `--undo <run_id>` that replays inverses
  in reverse. The hook (`report.steps[].result`) is already there.
- **Confidence scoring.** The planner already sees per-capability success rates;
  I'd surface a per-step confidence and let the agent flag low-confidence steps
  for confirmation instead of executing blind.
- **Multi-agent decomposition.** A planner agent that hands independent subtrees
  to specialist executors — the plan DAG (`depends_on`) already supports the fan-out.
- **Memory compaction.** `constraints`/`executions` grow unbounded; I'd summarise
  old executions into per-pattern aggregates once a pattern stabilises.

The deliberate trade-off: I went deep on **memory + synthesis + a measurable
learning loop** (the three "real vs cheap" axes) rather than shallowly touching
all four nice-to-haves.
