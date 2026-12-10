"""Run the five team-scoped searches in both chunking modes and check for leaks.

Run with: python3 test_search.py   (pytest also picks up test_search())
Rebuilds both collections first, so the results always match the files on disk.
"""
import logging
import sys

from loader import MODES, load_documents
from store import TeamFilterViolation, build_index, check_teams, search

# (caller, allowed_teams, query). allowed_teams stands in for what the API key will grant.
CASES = [
    ("hr",      {"hr", "all"},            "How many days of annual leave do employees get?"),
    ("finance", {"finance", "all"},       "What is the daily meal allowance for international travel?"),
    ("general", {"all"},                  "What is the salary range for Band C?"),
    ("finance", {"finance", "all"},       "salary bands"),
    ("any",     {"hr", "finance", "all"}, "work from another country"),
]
# Teams each caller must never see. "any" may see everything, so nothing is forbidden.
FORBIDDEN = {"hr": {"finance"}, "finance": {"hr"}, "general": {"hr", "finance"}, "any": set()}


def test_search():
    docs = load_documents()
    for mode in MODES:
        build_index(mode, docs)

    failures = []
    for mode in MODES:
        print(f"\n==================== mode: {mode} ====================")
        for caller, allowed, query in CASES:
            hits = search(query, allowed, k=5, mode=mode)  # check all 5, print the top 3
            print(f"\n[{caller}] allowed={sorted(allowed)}  q={query!r}")
            for i, h in enumerate(hits[:3], 1):
                print(f"  {i}. {h['score']:.3f}  [{h['team']}] {h['citation']}")
            for team in sorted(FORBIDDEN[caller]):
                leaked = [h["chunk_id"] for h in hits if h["team"] == team]
                print(f"  {'PASS' if not leaked else 'FAIL'}: no {team} chunk returned for {caller}"
                      + (f" -> leaked {leaked}" if leaked else ""))
                if leaked:
                    failures.append(f"{mode}/{caller}/{query}: {team} leaked {leaked}")

    # The safety check after the query must fire on a leaked chunk, not let it through.
    try:
        check_teams([{"chunk_id": "hr-salary-bands:x", "team": "hr"}], {"finance", "all"})
        failures.append("check_teams did not raise on an hr chunk for a finance caller")
        print("\nFAIL: post-query safety check let an hr chunk through")
    except TeamFilterViolation:
        print("\nPASS: post-query safety check raises on a chunk outside allowed teams")

    print(f"\n{'ALL ACCESS CHECKS PASSED' if not failures else f'{len(failures)} ACCESS CHECK(S) FAILED'}")
    assert not failures, "\n".join(failures)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        test_search()
    except AssertionError:
        sys.exit(1)
