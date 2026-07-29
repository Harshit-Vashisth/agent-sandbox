"""The ONE hard-coded platform primitive.

The agent is given exactly one capability at design time: the ability to make an
authenticated GitHub REST call. Every higher-level operation (create issue, add
label, open PR, ...) is *synthesised at runtime* on top of this primitive and
persisted into capability memory. This is deliberate — the assignment's "MUST
NOT hard-code tool implementations for every platform operation" is satisfied by
keeping this file the only place that speaks HTTP.
"""

from __future__ import annotations

import json as _json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field


@dataclass
class ApiResult:
    status: int
    body: object          # parsed JSON (dict/list) or raw text
    headers: dict
    method: str
    path: str

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


@dataclass
class GitHubClient:
    token: str
    repo: str             # "owner/name"
    base: str = "https://api.github.com"
    # Every request the agent makes in the current instruction is counted here.
    # This is the primary learning signal: real platform API calls per run.
    call_count: int = 0
    calls: list = field(default_factory=list)

    @property
    def owner(self) -> str:
        return self.repo.split("/", 1)[0]

    @property
    def name(self) -> str:
        return self.repo.split("/", 1)[1]

    def reset_counter(self) -> None:
        self.call_count = 0
        self.calls = []

    def request(self, method: str, path: str, json: dict | None = None,
                params: dict | None = None) -> ApiResult:
        """Make one authenticated GitHub API call.

        `path` may be absolute ("/repos/{owner}/{name}/issues") or a full URL.
        `{owner}`, `{repo}` and `{name}` placeholders are substituted so
        synthesised capabilities can stay repo-agnostic.
        """
        method = method.upper()
        path = (path
                .replace("{owner}", self.owner)
                .replace("{repo}", self.name)
                .replace("{name}", self.name))
        url = path if path.startswith("http") else self.base + path
        if params:
            from urllib.parse import urlencode
            url += ("&" if "?" in url else "?") + urlencode(params)

        data = _json.dumps(json).encode() if json is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "watermelon-autonomous-agent")
        if data is not None:
            req.add_header("Content-Type", "application/json")

        self.call_count += 1
        started = time.time()
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode() or ""
                result = ApiResult(resp.status, _parse(raw), dict(resp.headers),
                                   method, path)
        except urllib.error.HTTPError as e:
            raw = e.read().decode() or ""
            result = ApiResult(e.code, _parse(raw), dict(e.headers), method, path)
        except urllib.error.URLError as e:
            result = ApiResult(0, {"error": str(e.reason)}, {}, method, path)

        self.calls.append({
            "method": method, "path": path, "status": result.status,
            "ms": round((time.time() - started) * 1000),
        })
        return result


def _parse(raw: str):
    if not raw:
        return None
    try:
        return _json.loads(raw)
    except ValueError:
        return raw
