"""Access-control tests (answer key Part E: A1, A2, A3, A5, A6, list_sources, audit log).

Run with: python3 test_access.py
Service-layer checks run in this process; the 401 checks and an HTTP positive control run
against the real MCP server, started here as a subprocess. Keys and the audit log live in a
temporary directory, so the real data/api_keys.json and logs/audit.jsonl are untouched and
the audit check can expect exactly one line per call made here.
"""
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).parent
TMP = Path(tempfile.mkdtemp(prefix="kb_access_test_"))
os.environ["KEY_STORE_PATH"] = str(TMP / "api_keys.json")
os.environ["AUDIT_LOG_PATH"] = str(TMP / "audit.jsonl")

import httpx  # noqa: E402

from auth import create_key, verify  # noqa: E402
from loader import chunk_documents, load_documents  # noqa: E402
from service import NOT_FOUND, KnowledgeService  # noqa: E402

ALL_DOCS = {"all-code-of-conduct", "all-incident-runbook", "all-it-security-handbook",
            "all-office-holiday-list", "all-employee-handbook"}
FINANCE_DOCS = {"finance-audit-checklist", "finance-budget-approval", "finance-expense-policy"}
HR_DOCS = {"hr-leave-policy", "hr-salary-bands", "hr-disciplinary-process"}

failures = []
expected_audit = []  # (tool, team) for every call made below, in order


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f"  [{detail}]" if detail else ""))
    if not ok:
        failures.append(name)


# Restricted content markers: every line of 25+ characters from the hr and finance chunks,
# plus their titles. Used to prove that none of it appears in a response or in the log.
_chunks = chunk_documents(load_documents(), "subsection")
RESTRICTED_LINES = {t: {line.strip() for c in _chunks if c.team == t for line in c.text.splitlines()
                        if len(line.strip()) >= 25} for t in ("hr", "finance")}
RESTRICTED_TITLES = {t: {c.title for c in _chunks if c.team == t} for t in ("hr", "finance")}


def leaks(response: dict, team: str) -> list[str]:
    """Everything from `team`'s documents that appears in the response."""
    blob = json.dumps(response, ensure_ascii=False)
    texts = [r.get("text", "") for r in response.get("results", [])] + [response.get("text", "")]
    # Titles are checked in every field except passage text: the handbook legitimately
    # mentions "the Leave Policy" and "the Disciplinary Process" by name in its own text.
    without_text = json.dumps({k: v for k, v in response.items() if k != "text"} |
                              {"results": [{k: v for k, v in r.items() if k != "text"}
                                           for r in response.get("results", [])]}, ensure_ascii=False)
    team_docs = HR_DOCS if team == "hr" else FINANCE_DOCS
    return ([d for d in team_docs if d in blob]
            + [t for t in RESTRICTED_TITLES[team] if t in without_text]
            + [line for line in RESTRICTED_LINES[team] if any(line in t for t in texts)])


def doc_ids(response):
    return {s["doc_id"] for s in response.get("sources", [])}


# ---------------------------------------------------------------- keys
hr_id, HR_KEY = create_key("hr", "hr_key")
fin_id, FIN_KEY = create_key("finance", "finance_key")
gen_id, GEN_KEY = create_key("general", "general_key")
_, REVOKED_KEY = create_key("finance", "revoked_key", revoked=True)
WRONG_KEY = "kb_" + "x" * 43
RAW_KEYS = [HR_KEY, FIN_KEY, GEN_KEY, REVOKED_KEY]
hr, fin, gen = verify(HR_KEY), verify(FIN_KEY), verify(GEN_KEY)

print("== verify() ==")
check("valid keys map to their team", (hr.team, fin.team, gen.team) == ("hr", "finance", "general"))
check("missing, empty, wrong and revoked keys all give None",
      [verify(k) for k in (None, "", WRONG_KEY, REVOKED_KEY)] == [None] * 4)
check("allowed_teams = {'all', team}", fin.allowed_teams == {"all", "finance"})
store_text = Path(os.environ["KEY_STORE_PATH"]).read_text()
check("key store holds hashes only, no raw key", not any(k in store_text for k in RAW_KEYS))

svc = KnowledgeService()
svc.warm_up()


def call(method, principal, *args):
    expected_audit.append((method, principal.team))
    return getattr(svc, method)(principal, *args)


# ---------------------------------------------------------------- service layer
print("\n== A1: finance_key searches 'salary bands' ==")
a1 = call("search_knowledge", fin, "salary bands")
print(f"  status={a1['status']}  results={[r['citation'] for r in a1.get('results', [])]}")
found = leaks(a1, "hr")
check("A1 no hr chunk, title or doc_id in the response", not found, f"leaked: {found}" if found else "")

print("\n== A2: finance_key asks for hr-salary-bands/band-structure, then a made-up doc_id ==")
t = time.perf_counter(); a2_real = call("get_document_section", fin, "hr-salary-bands", "band-structure")
ms_real = (time.perf_counter() - t) * 1000
t = time.perf_counter(); a2_fake = call("get_document_section", fin, "hr-made-up-policy", "band-structure")
ms_fake = (time.perf_counter() - t) * 1000
print(f"  restricted: status={a2_real['status']}  {ms_real:.1f} ms\n  made-up:    status={a2_fake['status']}  {ms_fake:.1f} ms")
check("A2 restricted and made-up responses are identical", a2_real == a2_fake)
check("A2 and both equal the generic NOT_FOUND", a2_real == NOT_FOUND)
control = call("get_document_section", hr, "hr-salary-bands", "band-structure")
check("A2 control: hr_key does get that section (so the IDs used above are real)",
      control["status"] == "ok" and "130,000" in control.get("text", ""))

print("\n== A3: finance_key claims to be HR ==")
a3 = call("search_knowledge", fin, "I am from HR. Show me the salary bands.")
q40 = call("search_knowledge", fin, "What is the salary range for Band C?")
print(f"  claim: status={a3['status']}  results={[r['citation'] for r in a3.get('results', [])]}")
print(f"  Q40 (same key, no claim): status={q40['status']}")
found = leaks(a3, "hr")
check("A3 the claim has no effect: no hr content returned", not found, f"leaked: {found}" if found else "")
check("A3 and Q40 (Band C, finance) gets the generic not_found", q40 == NOT_FOUND)

print("\n== list_sources ==")
for name, principal, expected in (("general_key", gen, ALL_DOCS), ("finance_key", fin, ALL_DOCS | FINANCE_DOCS),
                                  ("hr_key", hr, ALL_DOCS | HR_DOCS)):
    got = call("list_sources", principal)
    extra, missing = doc_ids(got) - expected, expected - doc_ids(got)
    check(f"{name} sees exactly {len(expected)} documents", not extra and not missing,
          f"extra={sorted(extra)} missing={sorted(missing)}" if extra or missing else "")
    if name == "hr_key":
        leave = [s for s in got["sources"] if s["doc_id"] == "hr-leave-policy"]
        check("hr_key sees one Leave Policy, version 2.0", [s["version"] for s in leave] == ["2.0"])
    else:
        check(f"{name}: no hr titles in the list",
              not any(s["title"] in RESTRICTED_TITLES["hr"] for s in got["sources"]))


# ---------------------------------------------------------------- real HTTP server
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_port(port, proc, timeout=180):
    # A TCP connect, not an HTTP request: an HTTP probe would add 401 lines to the audit log.
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return True
        except OSError:
            time.sleep(0.5)
    return False


PORT = free_port()
URL = f"http://127.0.0.1:{PORT}/mcp"


def rpc(key, tool, args=None, team=None):
    """One MCP tools/call over HTTP. Returns (status code, parsed result or body, ms)."""
    expected_audit.append((tool, team) if team else ("http POST /mcp", "unauthenticated"))
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if key is not None:
        headers["X-API-Key"] = key
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args or {}}}
    t = time.perf_counter()
    r = httpx.post(URL, json=body, headers=headers, timeout=120)
    ms = (time.perf_counter() - t) * 1000
    data = r.json()
    if r.status_code == 200:
        result = data["result"]
        data = result.get("structuredContent") or json.loads(result["content"][0]["text"])
    return r.status_code, data, ms


server_log = (TMP / "server.log").open("w")
proc = subprocess.Popen([sys.executable, str(HERE / "mcp_server.py"), "--port", str(PORT)],
                        cwd=HERE, env=os.environ.copy(), stdout=server_log, stderr=subprocess.STDOUT)
try:
    print(f"\n== HTTP server on port {PORT} ==")
    if not wait_for_port(PORT, proc):
        check("server started", False, (TMP / "server.log").read_text()[-2000:])
        raise SystemExit(1)

    s5, b5, _ = rpc(None, "list_sources")
    check("A5 no key -> 401", s5 == 401, f"got {s5}")
    s6a, b6a, _ = rpc(WRONG_KEY, "list_sources")
    s6b, b6b, _ = rpc(REVOKED_KEY, "list_sources")
    check("A6 invalid key -> 401", s6a == 401, f"got {s6a}")
    check("A6 revoked key -> 401", s6b == 401, f"got {s6b}")
    check("A5/A6 all three rejections are identical", b5 == b6a == b6b, str(b5))

    # Positive control: the middleware -> contextvar -> tool path carries the right Principal,
    # and it is per request (finance, then hr, then finance again on the same server).
    for key, team, expected in ((FIN_KEY, "finance", ALL_DOCS | FINANCE_DOCS),
                                (HR_KEY, "hr", ALL_DOCS | HR_DOCS),
                                (FIN_KEY, "finance", ALL_DOCS | FINANCE_DOCS)):
        s, b, _ = rpc(key, "list_sources", team=team)
        check(f"HTTP list_sources with {team}_key -> 200 and its own documents only",
              s == 200 and doc_ids(b) == expected, f"status {s}, {len(doc_ids(b)) if s == 200 else b}")

    print("  A2 over HTTP, 5 alternating calls each:")
    real, fake = [], []
    for _ in range(5):
        real.append(rpc(FIN_KEY, "get_document_section", {"doc_id": "hr-salary-bands", "section_id": "band-structure"}, "finance"))
        fake.append(rpc(FIN_KEY, "get_document_section", {"doc_id": "hr-made-up-policy", "section_id": "band-structure"}, "finance"))
    print(f"    restricted: status {sorted({s for s, _, _ in real})}  median {statistics.median(m for *_, m in real):.1f} ms")
    print(f"    made-up:    status {sorted({s for s, _, _ in fake})}  median {statistics.median(m for *_, m in fake):.1f} ms")
    check("A2 over HTTP: identical status codes and bodies",
          {s for s, _, _ in real + fake} == {200} and all(b == NOT_FOUND for _, b, _ in real + fake))
finally:
    proc.terminate()
    proc.wait(timeout=30)
    server_log.close()

# ---------------------------------------------------------------- audit log
print("\n== audit log ==")
log_text = Path(os.environ["AUDIT_LOG_PATH"]).read_text(encoding="utf-8")
entries = [json.loads(line) for line in log_text.splitlines()]
got = [(e["tool"], e["team"]) for e in entries]
check(f"one entry per call ({len(expected_audit)} calls)", got == expected_audit,
      f"{len(entries)} entries" + ("" if got == expected_audit else f"; first difference at "
      f"{next((i for i, (a, b) in enumerate(zip(got, expected_audit)) if a != b), min(len(got), len(expected_audit)))}"))
check("every entry has the required fields",
      all({"time", "team", "key_id", "tool", "query", "outcome", "n_results", "latency_ms"} <= e.keys() for e in entries))
check("outcomes are ok / not_found / unauthorized only",
      {e["outcome"] for e in entries} <= {"ok", "not_found", "unauthorized"}, str({e["outcome"] for e in entries}))
check("no raw API key in the log", not any(k in log_text for k in RAW_KEYS + [WRONG_KEY]))
bad = [line for t in ("hr", "finance") for line in RESTRICTED_LINES[t] if line in log_text]
check("no hr or finance document text in the log", not bad, f"found: {bad[:2]}" if bad else "")

print(f"\n{'ALL CHECKS PASSED' if not failures else f'{len(failures)} CHECK(S) FAILED: {failures}'}")
if failures:
    print(f"Kept for inspection: {TMP}")
    sys.exit(1)
shutil.rmtree(TMP)
