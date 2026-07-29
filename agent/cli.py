"""Command-line front end.

  python run.py "create an issue titled 'Login timeout' ..."   run one instruction
  python run.py                                                interactive REPL
  python run.py --metrics                                      show learning curves
  python run.py --memory                                       dump memory state
"""

from __future__ import annotations

import json
import sys

from .config import Config
from .core import AgentCore, RunOutcome
from .metrics import all_patterns, learning_table

_BOLD = "\033[1m"; _DIM = "\033[2m"; _R = "\033[0m"
_GREEN = "\033[32m"; _RED = "\033[31m"; _YELLOW = "\033[33m"


def _c(text, colour):
    return f"{colour}{text}{_R}"


def print_report(outcome: RunOutcome) -> None:
    rep = outcome.report
    status_colour = {"ok": _GREEN, "partial": _YELLOW, "failed": _RED}[rep.status]
    print()
    print(_c(rep.summary_line(), status_colour))
    print(_DIM + "instruction: " + rep.instruction + _R)
    print(_DIM + "pattern:     " + rep.pattern + _R)

    for s in rep.steps:
        icon = {"ok": _c("✓", _GREEN), "failed": _c("✗", _RED),
                "skipped": _c("−", _YELLOW)}[s.status]
        tag = _c(" [synthesised]", _YELLOW) if s.synthesised else ""
        print(f"  {icon} {_BOLD}{s.intent}{_R}{tag}  {_DIM}{s.description}{_R}")
        if s.decision:
            print(f"      {_DIM}decision:{_R} {s.decision}")
        if s.error:
            print(f"      {_c('error:', _RED)} {s.error}")
        print(f"      {_DIM}{s.api_calls} API call(s), {s.ms} ms{_R}")

    if rep.notes:
        print(_DIM + "  notes:" + _R)
        for n in rep.notes:
            print(f"    {_DIM}· {n}{_R}")

    # Memory diff — what changed and why.
    diff = _memory_diff(outcome.memory_before, outcome.memory_after)
    if diff:
        print(_BOLD + "  memory changes:" + _R)
        for line in diff:
            print("    " + line)
    print(f"  {_DIM}tokens: {rep.tokens_in} in / {rep.tokens_out} out{_R}")


def _memory_diff(before: dict, after: dict) -> list:
    lines = []
    new_caps = set(after["capabilities"]) - set(before["capabilities"])
    for name in sorted(new_caps):
        lines.append(_c(f"+ capability '{name}' synthesised & registered", _GREEN))
    b_cons = {(c["capability"], c["detail"]) for c in before["constraints"]}
    for c in after["constraints"]:
        if (c["capability"], c["detail"]) not in b_cons:
            extra = f" → prerequisite '{c['repair']}'" if c.get("repair") else ""
            lines.append(_c(f"+ learned constraint on '{c['capability']}': "
                            f"{c['detail']}{extra}", _GREEN))
    return lines


def _run_one(agent: AgentCore, instruction: str) -> None:
    outcome = agent.run(instruction)
    print_report(outcome)
    # Show the learning curve for this pattern after each run.
    print()
    print(learning_table(agent.exe, outcome.report.pattern))


def main(argv: list[str]) -> int:
    cfg = Config.load()
    agent = AgentCore(cfg)
    try:
        if argv and argv[0] == "--metrics":
            for p in all_patterns(agent.exe):
                print(learning_table(agent.exe, p)); print()
            return 0
        if argv and argv[0] == "--memory":
            print(json.dumps(agent.caps.snapshot(), indent=2, default=str))
            return 0
        if argv:
            _run_one(agent, " ".join(argv))
            return 0
        # interactive
        print("Autonomous GitHub agent. Type an instruction, or 'quit'.")
        print(f"Repo: {cfg.github_repo}   Model: {cfg.model}\n")
        while True:
            try:
                line = input("» ").strip()
            except (EOFError, KeyboardInterrupt):
                print(); break
            if line.lower() in ("quit", "exit", "q"):
                break
            if not line:
                continue
            try:
                _run_one(agent, line)
            except Exception as e:  # noqa: BLE001 - keep the REPL alive
                print(_c(f"error: {e}", _RED))
            print()
        return 0
    finally:
        agent.close()
