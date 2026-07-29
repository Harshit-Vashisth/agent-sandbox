from __future__ import annotations

import os
from dataclasses import dataclass

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:  # dotenv is optional
    pass


@dataclass
class Config:
    groq_api_key: str
    model: str
    github_token: str
    github_repo: str
    db_path: str

    @classmethod
    def load(cls) -> "Config":
        missing = [k for k in ("GROQ_API_KEY", "GITHUB_TOKEN", "GITHUB_REPO")
                   if not os.environ.get(k)]
        if missing:
            raise SystemExit(
                "Missing required env vars: " + ", ".join(missing) +
                "\nCopy .env.example to .env and fill it in.")
        return cls(
            groq_api_key=os.environ["GROQ_API_KEY"],
            model=os.environ.get("AGENT_MODEL", "qwen/qwen3.6-27b"),
            github_token=os.environ["GITHUB_TOKEN"],
            github_repo=os.environ["GITHUB_REPO"],
            db_path=os.environ.get("AGENT_DB", "memory.db"),
        )
