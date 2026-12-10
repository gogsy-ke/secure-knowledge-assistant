"""KnowledgeService: the one place where permissions are enforced.

Every entry point (MCP tools now, the /ask API and the agent later) goes through these
three methods with a Principal. Permission checks live here in code, never in a prompt:
a prompt can be talked out of a rule, a where clause cannot.
"""
from __future__ import annotations

import logging
import re
import time

import audit
from auth import Principal
from loader import version_key
from store import (TeamFilterViolation, check_teams, get_collection, get_model, get_reranker,
                   rerank_threshold, search_reranked)

log = logging.getLogger(__name__)

MODE = "subsection"  # Step 4 eval: best hit@1 / exact citations, and the threshold was tuned on it
TOP_K = 5
MAX_INPUT_CHARS = 1000

# The one response for "nothing you may see". Used when nothing relevant is found, when the
# doc_id does not exist, and when it exists but belongs to another team: same status, same
# text, same shape. Telling those apart would reveal that a restricted document exists.
NOT_FOUND = {"status": "not_found", "message": "I don't know. No matching information was found."}


def min_rerank_score() -> float:
    """MIN_RERANK_SCORE: chunks must score above this to be returned.

    It is the RERANK_THRESHOLD setting in .env (currently -1.0), one setting, not two.
    Where -1.0 came from (Step 4 eval, subsection mode): the refusal cases (questions 36-44)
    topped out at -4.17 and the weakest answerable question scored +1.74, so -1.0 sits in
    the gap with about 3 points of margin each side. Only 9 refusal cases, though: a small
    sample, so revisit it as the eval set grows. It does not catch "on-topic chunk without
    the fact" (Q41 scores +4.10); that has to be handled when the answer is generated.
    """
    return rerank_threshold()


def section_id(heading: str) -> str:
    """Stable URL-style ID for a section: "5.3 Working from Another Location" ->
    "5-3-working-from-another-location", "Band Structure" -> "band-structure"."""
    return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


def _valid(*values) -> bool:
    return all(isinstance(v, str) and v.strip() and len(v) <= MAX_INPUT_CHARS for v in values)


class KnowledgeService:
    def warm_up(self) -> None:
        """Load both models and open the collection, so the first real call is not slow
        (and timing tests compare like with like)."""
        get_model(), get_reranker(), get_collection(MODE)

    # ---- public methods: each one is audited exactly once ----

    def search_knowledge(self, principal: Principal, query: str) -> dict:
        return self._audited("search_knowledge", principal, query, lambda: self._search(principal, query))

    def get_document_section(self, principal: Principal, doc_id: str, section_id: str) -> dict:
        return self._audited("get_document_section", principal, f"{doc_id}/{section_id}",
                             lambda: self._section(principal, doc_id, section_id))

    def list_sources(self, principal: Principal) -> dict:
        return self._audited("list_sources", principal, None, lambda: self._sources(principal))

    # ---- implementation ----

    def _audited(self, tool, principal, query, fn) -> dict:
        start = time.perf_counter()
        outcome, n = "error", 0
        try:
            if not isinstance(principal, Principal):
                # Defence in depth: the transport should already have rejected this.
                outcome = "unauthorized"
                raise PermissionError("unauthorized")
            response, n = fn()
            outcome = response["status"]
            return response
        except TeamFilterViolation:
            # The where clause failed to filter. Fail closed with the generic answer, so even
            # this bug reveals nothing to the caller. The server log gets chunk IDs, no text.
            log.exception("team filter violation in %s for key %s", tool, principal.key_id)
            return dict(NOT_FOUND)
        except PermissionError:
            raise
        except Exception:
            # Never pass internal error details to the caller; they stay in the server log.
            log.exception("%s failed", tool)
            raise RuntimeError("internal error") from None
        finally:
            audit.record(tool, principal if isinstance(principal, Principal) else None,
                         query, outcome, n, (time.perf_counter() - start) * 1000)

    def _allowed_chunks(self, principal: Principal, doc_id: str | None = None) -> list[dict]:
        """All chunks the caller may see, optionally for one doc_id, in document order.

        The team filter is part of the Chroma where clause, so restricted chunks never leave
        the database. A restricted doc_id and a made-up one both come back empty from the
        same query: one code path, so the same response and the same timing.
        """
        where = {"team": {"$in": sorted(principal.allowed_teams)}}
        if doc_id is not None:
            where = {"$and": [where, {"doc_id": doc_id}]}
        res = get_collection(MODE).get(where=where, include=["metadatas", "documents"])
        chunks = [{**m, "text": d} for m, d in zip(res["metadatas"], res["documents"])]
        check_teams(chunks, principal.allowed_teams)
        return sorted(chunks, key=lambda c: c["chunk_id"])  # ids end in a zero-padded position

    def _search(self, principal: Principal, query: str):
        if not _valid(query):
            return dict(NOT_FOUND), 0
        threshold = min_rerank_score()
        hits = search_reranked(query, principal.allowed_teams, k=TOP_K, mode=MODE, apply_threshold=False)
        hits = [h for h in hits if h["rerank_score"] > threshold]
        if not hits:
            return dict(NOT_FOUND), 0
        return {"status": "ok", "results": [{
            "citation": h["citation"], "doc_id": h["doc_id"], "title": h["title"],
            "version": h["version"], "date": h["date"], "section_id": section_id(h["section"]),
            "text": h["text"], "rerank_score": h["rerank_score"],
        } for h in hits]}, len(hits)

    def _section(self, principal: Principal, doc_id: str, sec_id: str):
        if not _valid(doc_id, sec_id):
            return dict(NOT_FOUND), 0
        for c in self._allowed_chunks(principal, doc_id):
            if section_id(c["section"]) == sec_id:
                return {"status": "ok", "doc_id": c["doc_id"], "title": c["title"],
                        "version": c["version"], "date": c["date"], "section_id": sec_id,
                        "citation": c["citation"], "text": c["text"]}, 1
        return dict(NOT_FOUND), 0

    def _sources(self, principal: Principal):
        docs: dict[str, dict] = {}
        for c in self._allowed_chunks(principal):
            doc = docs.get(c["doc_id"])
            # The index already holds only the latest version (loader.keep_latest); this
            # keeps list_sources correct even if an older version is ever indexed.
            if doc is None or version_key(c["version"]) > version_key(doc["version"]):
                doc = docs[c["doc_id"]] = {"title": c["title"], "doc_id": c["doc_id"],
                                           "version": c["version"], "date": c["date"], "sections": []}
            if c["version"] == doc["version"]:
                doc["sections"].append({"section_id": section_id(c["section"]), "heading": c["section"]})
        sources = sorted(docs.values(), key=lambda d: d["doc_id"])
        return {"status": "ok", "sources": sources}, len(sources)
