"""Capability synthesis at runtime.

When the planner needs an operation the agent has no capability for, the
synthesiser: (1) reasons about what the operation must do, (2) generates a Python
capability on top of the single `github_request` primitive, (3) tests it by
actually running it against the live API, and (4) retries with the error fed back
if it fails — up to N attempts. On success the caller persists the code into
capability memory so it is never synthesised again.

This is the "real" version, not a lookup table: the model writes fresh code and
we execute it; what survives is a tested implementation, keyed by intent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .llm import LLM
from .platform import SandboxError, load_capability

_SYSTEM = """You write a single Python capability that performs one GitHub \
operation using ONLY a provided `github_request` function. You never import \
anything and never touch the network directly.

`github_request(method, path, json=None, params=None)` returns an object with \
attributes `.ok` (bool), `.status` (int) and `.body` (parsed JSON). In `path` \
you may use the placeholders `{owner}`, `{repo}` and `{name}` for the target \
repository — they are substituted for you (both `{repo}` and `{name}` mean the \
repository name).

Contract — output EXACTLY this JSON object and nothing else:
{
  "name": "<snake_case_operation_name>",
  "signature": "<one line describing the args dict this capability expects>",
  "description": "<one line: what it does>",
  "code": "<python source defining `def capability(args, github_request):`>"
}

The `capability` function MUST:
  - read what it needs from the `args` dict,
  - make the necessary github_request call(s),
  - return a dict: {"ok": <bool>, "status": <int>, "data": <response body>}.
Keep it minimal — do NOT add existence checks, retries, or extra API calls that
the operation does not strictly require. Prerequisites are handled by the planner,
not inside the capability."""

# A small reference so the model does not have to guess endpoints.
_REST_HINTS = """GitHub REST quick reference (relative to /repos/{owner}/{repo}):
  create issue        POST   /repos/{owner}/{repo}/issues            {title, body}
  list issues         GET    /repos/{owner}/{repo}/issues            params: state, labels, assignee
  comment on issue    POST   /repos/{owner}/{repo}/issues/{n}/comments {body}
  add labels to issue POST   /repos/{owner}/{repo}/issues/{n}/labels {labels:[...]}
  create label        POST   /repos/{owner}/{repo}/labels            {name, color}
  list labels         GET    /repos/{owner}/{repo}/labels
  close/update issue  PATCH  /repos/{owner}/{repo}/issues/{n}        {state, ...}
  create milestone    POST   /repos/{owner}/{repo}/milestones        {title}
  assign issue        POST   /repos/{owner}/{repo}/issues/{n}/assignees {assignees:[...]}
Use the exact numeric issue number the args provide."""


@dataclass
class SynthResult:
    ok: bool
    name: str = ""
    signature: str = ""
    description: str = ""
    code: str = ""
    result: object = None
    attempts: int = 0
    error: str | None = None
    trace: list = field(default_factory=list)


class Synthesizer:
    def __init__(self, llm: LLM, max_attempts: int = 3):
        self.llm = llm
        self.max_attempts = max_attempts

    def synthesize(self, intent: str, description: str, args: dict,
                   run_fn, known_constraints: list[str] | None = None) -> SynthResult:
        """Generate → test → (retry) a capability for `intent`.

        `run_fn(code) -> (ok: bool, result: dict)` executes the candidate against
        the live API. `intent` is the desired capability name; the model may
        confirm or refine it.
        """
        feedback = ""
        constraint_note = ""
        if known_constraints:
            constraint_note = ("\nConstraints already learned about this kind of "
                               "operation:\n- " + "\n- ".join(known_constraints))
        trace: list = []
        last = SynthResult(ok=False)

        for attempt in range(1, self.max_attempts + 1):
            prompt = (
                f"{_REST_HINTS}\n\n"
                f"Operation needed (intent name hint): {intent}\n"
                f"What it should do: {description}\n"
                f"Example args it will receive: {args}"
                f"{constraint_note}"
                f"{feedback}"
            )
            try:
                spec = self.llm.complete_json(_SYSTEM, prompt)
                code = spec["code"]
                load_capability(code)  # compile-time check before running it
            except (KeyError, SandboxError, ValueError) as e:
                trace.append({"attempt": attempt, "phase": "generate", "error": str(e)})
                feedback = f"\n\nYour previous attempt did not compile: {e}. Fix it."
                last = SynthResult(ok=False, attempts=attempt, error=str(e), trace=trace)
                continue

            ok, result = run_fn(code)
            trace.append({"attempt": attempt, "phase": "test",
                          "ok": ok, "result": _short(result)})
            if ok:
                return SynthResult(
                    ok=True, name=spec.get("name", intent),
                    signature=spec.get("signature", ""),
                    description=spec.get("description", description),
                    code=code, result=result, attempts=attempt, trace=trace)

            err = _short(result)
            feedback = (f"\n\nYour previous attempt ran but the API rejected it: "
                        f"{err}. Diagnose and fix the request.")
            last = SynthResult(ok=False, name=spec.get("name", intent),
                               code=code, result=result, attempts=attempt,
                               error=str(err), trace=trace)
        return last


def _short(obj) -> str:
    s = repr(obj)
    return s if len(s) <= 300 else s[:300] + "…"
