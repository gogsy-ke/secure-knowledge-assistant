"""Append-only audit log: one JSON line per call, logs/audit.jsonl by default.

Logged: when, who (team and key_id, never the raw key), which tool, the query, the outcome,
how many results and how long it took. Never logged: raw keys or any document text. The
caller passes counts, not results, so document text cannot end up here by accident.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_LOG = Path(__file__).parent / "logs" / "audit.jsonl"
MAX_QUERY_CHARS = 500  # bounds the size of each line; queries come from callers
_lock = threading.Lock()  # tools run in worker threads; keep lines from interleaving


def log_path() -> Path:
    return Path(os.environ.get("AUDIT_LOG_PATH", DEFAULT_LOG))


def record(tool: str, principal, query: str | None, outcome: str, n_results: int,
           latency_ms: float) -> None:
    entry = {
        "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "team": principal.team if principal else "unauthenticated",
        "key_id": principal.key_id if principal else None,
        "tool": tool,
        "query": query[:MAX_QUERY_CHARS] if isinstance(query, str) else query,
        "outcome": outcome,  # ok | not_found | unauthorized | error
        "n_results": n_results,
        "latency_ms": round(latency_ms, 1),
    }
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
