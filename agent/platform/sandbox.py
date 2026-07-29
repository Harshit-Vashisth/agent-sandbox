"""Executes a synthesised capability in a restricted namespace.

A capability is a small Python module (a string) that defines:

    def capability(args: dict, github_request) -> dict

`github_request(method, path, json=None, params=None)` is the ONLY external
surface the code is given — it is the bound platform primitive. No filesystem,
no network beyond GitHub, no `import` of arbitrary modules. This is what makes
"synthesis" real (the model writes and we run new code) without giving that code
free rein over the machine.
"""

from __future__ import annotations

import types

# A deliberately small allow-list of builtins the generated code may use.
import builtins as _b

# True / False / None are keywords and are always available — they are not
# attributes of the builtins module, so they are intentionally omitted here.
_SAFE_BUILTINS = {
    k: getattr(_b, k)
    for k in (
        "len", "range", "enumerate", "list", "dict", "set", "tuple", "str",
        "int", "float", "bool", "sorted", "sum", "min", "max", "any", "all",
        "zip", "map", "filter", "isinstance", "print", "reversed", "abs",
        "round", "repr", "KeyError", "ValueError", "TypeError", "Exception",
        "RuntimeError",
    )
}


class SandboxError(RuntimeError):
    pass


def load_capability(code: str, func_name: str = "capability"):
    """Compile a capability module string and return its callable."""
    module = types.ModuleType("synth_capability")
    namespace = {"__builtins__": _SAFE_BUILTINS}
    try:
        exec(compile(code, "<synth_capability>", "exec"), namespace)
    except Exception as e:  # noqa: BLE001 - surface compile-time failures verbatim
        raise SandboxError(f"capability failed to compile: {e}") from e
    fn = namespace.get(func_name)
    if not callable(fn):
        raise SandboxError(f"capability must define `def {func_name}(args, github_request)`")
    return fn


def run_capability(code: str, args: dict, github_request, func_name: str = "capability"):
    fn = load_capability(code, func_name)
    return fn(args, github_request)
