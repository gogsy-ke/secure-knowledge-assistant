"""API keys, teams and the Principal.

Keys are stored only as SHA-256 hashes in a small JSON file. A plain fast hash is enough
here, unlike for passwords: the keys are 256-bit random values, so there is nothing to
brute-force or look up in a dictionary, and no salt or slow hash (bcrypt) is needed.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

TEAMS = ("hr", "finance", "general")
DEFAULT_STORE = Path(__file__).parent / "data" / "api_keys.json"


@dataclass(frozen=True)
class Principal:
    """Who is calling. Built only by verify(), from the key record: never from the
    question text, a tool argument or a header other than the key itself."""
    key_id: str
    team: str

    @property
    def allowed_teams(self) -> frozenset[str]:
        # Every key sees the company-wide "all" documents plus its own team's.
        return frozenset({"all", self.team})


def store_path() -> Path:
    # Read at call time, so tests can point at a temporary store.
    return Path(os.environ.get("KEY_STORE_PATH", DEFAULT_STORE))


def _hash(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _load() -> list[dict]:
    # Re-read on every call: the file is tiny, and a revocation takes effect on the next
    # request without restarting the server.
    path = store_path()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _save(records: list[dict]) -> None:
    # Write to a temp file and rename, so a crash mid-write cannot corrupt the store.
    # Mode 0600: only the service account can read the hashes.
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(records, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def create_key(team: str, label: str, revoked: bool = False) -> tuple[str, str]:
    """Create a key and return (key_id, raw_key). The raw key is never stored."""
    if team not in TEAMS:
        raise ValueError(f"team must be one of {TEAMS}, got {team!r}")
    raw_key = "kb_" + secrets.token_urlsafe(32)
    # key_id is random too, not derived from the key, so logging it reveals nothing.
    key_id = "key_" + secrets.token_hex(6)
    records = _load()
    records.append({
        "key_id": key_id, "key_hash": _hash(raw_key), "team": team, "label": label,
        "revoked": revoked, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    _save(records)
    return key_id, raw_key


def revoke(key_id: str) -> bool:
    records = _load()
    found = False
    for r in records:
        if r["key_id"] == key_id:
            r["revoked"] = found = True
    _save(records)
    return found


def verify(raw_key: str | None) -> Principal | None:
    """Return the Principal for a valid key, else None.

    Missing, wrong and revoked keys all return None, so callers cannot tell them apart.
    The work done is the same in every case: always hash (an empty string if the key is
    missing), always compare against every record with hmac.compare_digest (constant-time,
    no early exit on a match), and only then decide. So the response time does not reveal
    whether a key exists, is revoked, or how many leading characters were right.
    """
    candidate = _hash(raw_key or "")
    match = None
    for record in _load():
        if hmac.compare_digest(candidate, record["key_hash"]):
            match = record
    if not raw_key or match is None or match.get("revoked") or match.get("team") not in TEAMS:
        return None  # an unknown team in the store fails closed as well
    return Principal(key_id=match["key_id"], team=match["team"])
