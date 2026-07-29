"""Package root.

Kept lightweight on purpose: importing `agent` (or its memory/platform
subpackages) must not require the LLM SDK. AgentCore is exposed lazily so tools
that only touch memory or the sandbox don't pull in `groq`.
"""

from .config import Config

__all__ = ["Config", "AgentCore", "RunOutcome"]


def __getattr__(name):  # PEP 562 lazy import
    if name in ("AgentCore", "RunOutcome"):
        from .core import AgentCore, RunOutcome
        return {"AgentCore": AgentCore, "RunOutcome": RunOutcome}[name]
    raise AttributeError(name)
