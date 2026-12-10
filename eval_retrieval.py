"""Retrieval eval: questions 1-35 in four setups, the top scores of refusals 36-44, and
the effect of the configured RERANK_THRESHOLD.

Run with: python3 eval_retrieval.py
Uses the persisted Chroma collections (built on first use). Parts 1 and 2 measure the raw
ranking (no threshold); part 3 runs search_reranked exactly as the app will, threshold on.
"""
import logging

from eval_cases import ANSWERABLE, KEY_TEAMS, REFUSALS
from loader import MODES
from store import rerank_threshold, search, search_reranked

K = 5
SETUPS = [(mode, rerank) for mode in MODES for rerank in (False, True)]


def run(case, mode, rerank, teams=None, k=K):
    """Raw ranking: the threshold is off so every question gets k results to score."""
    teams = teams or KEY_TEAMS[case.key]
    if rerank:
        return search_reranked(case.question, teams, k=k, mode=mode, apply_threshold=False)
    return search(case.question, teams, k=k, mode=mode)


def keys_for(case):
    # "any" questions are run under every key; a refusal must hold for all of them.
    return list(KEY_TEAMS) if case.key == "any" else [case.key]


def covers(hit: dict, doc_id: str, section: str) -> bool:
    """Does this chunk contain the expected section?

    Handbook sections are numbered ("5.3"). A subsection chunk matches on its number; a
    chapter chunk ("5. Remote and Hybrid Working") contains every 5.x subsection, so it
    matches on the chapter number. Short-document sections match on the exact heading.
    """
    if hit["doc_id"] != doc_id:
        return False
    if section[0].isdigit():
        if hit["section"].split()[0] == section:
            return True
        is_chapter_chunk = hit["section"] == hit["chapter"]
        return is_chapter_chunk and hit["chapter"].split()[0] == section.split(".")[0] + "."
    return hit["section"] == section


def exact(hit: dict, doc_id: str, section: str) -> bool:
    """Does the citation name the expected section itself (not just the chapter around it)?"""
    if hit["doc_id"] != doc_id:
        return False
    return hit["section"].split()[0] == section if section[0].isdigit() else hit["section"] == section


def first_rank(hits, case, match) -> int | None:
    for rank, h in enumerate(hits, 1):
        if any(match(h, d, s) for d, s in case.expected):
            return rank
    return None


def label(mode, rerank):
    return f"{mode}{' + rerank' if rerank else ''}"


def main():
    # ---- Part 1: hit@1, hit@5, MRR on questions 1-35 ----
    ranks = {}  # (setup, question number) -> rank of first covering chunk, or None
    summary = []
    for mode, rerank in SETUPS:
        hit1 = hit5 = rr = exact1 = 0
        missed = []
        for case in ANSWERABLE:
            hits = run(case, mode, rerank)
            r = first_rank(hits, case, covers)
            ranks[(mode, rerank), case.number] = r
            hit1 += r == 1
            hit5 += r is not None
            rr += 1 / r if r else 0
            exact1 += first_rank(hits[:1], case, exact) == 1
            if r is None:
                missed.append(case.number)
        n = len(ANSWERABLE)
        summary.append((label(mode, rerank), hit1 / n, hit5 / n, rr / n, exact1 / n, missed))

    print(f"Retrieval on questions 1-35 (k={K})\n")
    print(f"{'setup':<20} {'hit@1':>6} {'hit@5':>6} {'MRR':>6} {'exact@1':>8}  missed at top 5")
    for name, h1, h5, mrr, ex1, missed in summary:
        print(f"{name:<20} {h1:>6.3f} {h5:>6.3f} {mrr:>6.3f} {ex1:>8.3f}  {missed or '-'}")
    print("\nexact@1 = the top citation names the expected section itself. A chapter chunk can"
          "\nnever do this for a handbook subsection; it can only contain it.")

    print("\nRank of the first correct chunk per question ('-' = not in top 5)\n")
    print("  Q  " + "".join(f"{label(m, r):>20}" for m, r in SETUPS))
    for case in ANSWERABLE:
        row = "".join(f"{(ranks[s, case.number] or '-'):>20}" for s in SETUPS)
        print(f"{case.number:>3}  {row}")

    # ---- Part 2: top scores of refusals vs answerable questions ----
    for mode in MODES:
        print(f"\n==== Top-1 scores, mode: {mode} ====")
        # Lowest top-1 score among answerable questions (top-1 regardless of correctness).
        ans_vec, ans_rr = [], []
        for case in ANSWERABLE:
            ans_vec.append((run(case, mode, False, k=1)[0]["score"], case.number))
            ans_rr.append((run(case, mode, True, k=1)[0]["rerank_score"], case.number))
        min_vec, min_rr = min(ans_vec), min(ans_rr)

        print(f"{'Q':>3} {'key':<8} {'top vector':>11} {'top rerank':>11}   "
              f"{'lowest answerable: vector':>26} {'rerank':>9}")
        ref_vec, ref_rr = [], []
        for case in REFUSALS:
            # For "any" questions the highest score across keys is the worst case.
            keys = keys_for(case)
            vec = max((run(case, mode, False, KEY_TEAMS[k], k=1)[0]["score"], k) for k in keys)
            rr = max((run(case, mode, True, KEY_TEAMS[k], k=1)[0]["rerank_score"], k) for k in keys)
            ref_vec.append(vec[0])
            ref_rr.append(rr[0])
            key = case.key if case.key != "any" else f"any({vec[1]})"
            print(f"{case.number:>3} {key:<8} {vec[0]:>11.3f} {rr[0]:>11.3f}   "
                  f"{min_vec[0]:>19.3f} (Q{min_vec[1]}) {min_rr[0]:>9.3f} (Q{min_rr[1]})")
        for name, ref, low in (("vector", ref_vec, min_vec), ("rerank", ref_rr, min_rr)):
            gap = low[0] - max(ref)
            print(f"  {name}: highest refusal {max(ref):.3f} vs lowest answerable {low[0]:.3f} "
                  f"(Q{low[1]}) -> gap {gap:+.3f} ({'separable' if gap > 0 else 'overlap'})")

    # ---- Part 3: search_reranked as shipped, with the configured threshold ----
    threshold = rerank_threshold()
    print(f"\n==== Part 3: search_reranked with RERANK_THRESHOLD={threshold} (from .env) ====")
    for mode in MODES:
        refused_wrongly, dropped, hit1, hit5 = [], [], 0, 0
        for case in ANSWERABLE:
            hits = search_reranked(case.question, KEY_TEAMS[case.key], k=K, mode=mode)
            r = first_rank(hits, case, covers)
            hit1 += r == 1
            hit5 += r is not None
            if not hits:
                refused_wrongly.append(case.number)
            elif r is None:
                dropped.append(case.number)  # raw top 5 had it; the threshold removed it

        refused, answered = [], []
        for case in REFUSALS:
            results = {k: search_reranked(case.question, KEY_TEAMS[k], k=1, mode=mode) for k in keys_for(case)}
            got = [(k, r[0]) for k, r in results.items() if r]
            (answered if got else refused).append((case.number, got))

        n = len(ANSWERABLE)
        print(f"\n[{mode}]")
        print(f"  answerable 1-35: hit@1 {hit1 / n:.3f}  hit@5 {hit5 / n:.3f}")
        print(f"    wrongly refused (no chunk passed the threshold): {refused_wrongly or '-'}")
        print(f"    answered, but correct chunk dropped by threshold: {dropped or '-'}")
        print(f"  refusals 36-44: {len(refused)}/{len(REFUSALS)} return nothing "
              f"{[q for q, _ in refused]}")
        for q, got in answered:
            for key, h in got:
                print(f"    Q{q} [{key}] still returns: {h['rerank_score']:.3f}  {h['citation']}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.ERROR)
    main()
