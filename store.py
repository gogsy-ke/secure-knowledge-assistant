"""Embedding and vector-store layer on top of loader.py.

Embed chunks with bge-small, store them in persistent ChromaDB (one collection per
chunking mode), search with a team filter, and rerank with a cross-encoder.
No LLM, no API yet.

Build both collections:  python3 store.py
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import chromadb
from chromadb.config import Settings
from chromadb.errors import ChromaError
from dotenv import load_dotenv
from sentence_transformers import CrossEncoder, SentenceTransformer

from loader import MODES, Chunk, chunk_documents, load_documents

# Settings come from .env next to this file. Variables already set in the environment win,
# so a deployment can override a value without editing the file.
load_dotenv(Path(__file__).parent / ".env")

MODEL_NAME = "BAAI/bge-small-en-v1.5"
# bge models are trained asymmetrically: queries get this instruction prefix, passages
# get none. Leaving it off the query (or adding it to passages) lowers retrieval quality.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
RERANK_MODEL_NAME = "cross-encoder/ms-marco-MiniLM-L-6-v2"
DB_DIR = Path(__file__).parent / "chroma_db"


class TeamFilterViolation(RuntimeError):
    """A search returned a chunk from a team the caller may not see. Should never happen."""


@lru_cache(maxsize=1)
def get_model() -> SentenceTransformer:
    # Loaded once per process: model load takes seconds, encoding a query takes milliseconds.
    return SentenceTransformer(MODEL_NAME, device="cpu")


@lru_cache(maxsize=1)
def get_client():
    # Telemetry off: nothing about this data or its usage should leave the machine.
    return chromadb.PersistentClient(path=str(DB_DIR), settings=Settings(anonymized_telemetry=False))


def collection_name(mode: str) -> str:
    # One collection per chunking mode, so the two can be compared side by side.
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    return f"policy_chunks_{mode}"


def passage_text(chunk: Chunk) -> str:
    """What gets embedded: the headings plus the body.

    The citation is "title > chapter > section" with duplicates removed, so it carries all
    three headings. Headings add context that the body often lacks: "Annual Leave" says
    "24 days" without saying "leave policy". Note that bge-small reads at most 512 tokens,
    so very long chapter-mode chunks (some handbook chapters) are truncated when embedded.
    That is one of the trade-offs the chapter/subsection comparison should show.
    """
    return f"{chunk.citation}\n\n{chunk.text}"


def embed(texts: list[str]) -> list[list[float]]:
    # normalize_embeddings=True puts all vectors on the unit sphere, so distance maps
    # directly onto cosine similarity (see _score).
    return get_model().encode(texts, normalize_embeddings=True, batch_size=32).tolist()


def build_index(mode: str, docs: list[dict] | None = None):
    """(Re)build the collection for one mode from the docs on disk.

    It is rebuilt from scratch instead of updated in place: with a few hundred chunks that
    takes seconds on CPU, and it guarantees the store never keeps chunks from deleted files
    or superseded versions.
    """
    name = collection_name(mode)
    chunks = chunk_documents(docs if docs is not None else load_documents(), mode)
    client = get_client()
    try:
        client.delete_collection(name)
    except (ValueError, ChromaError):
        pass  # did not exist yet (older Chroma raises ValueError, newer raises NotFoundError)
    # embedding_function=None: we always pass our own vectors, and this stops Chroma from
    # downloading its default embedding model. Cosine is set explicitly rather than relying
    # on Chroma's default (squared L2), so distance = 1 - cosine similarity; see _score.
    collection = client.create_collection(name, embedding_function=None, metadata={"hnsw:space": "cosine"})
    collection.add(
        ids=[c.chunk_id for c in chunks],
        embeddings=embed([passage_text(c) for c in chunks]),
        documents=[c.text for c in chunks],
        metadatas=[{
            "chunk_id": c.chunk_id, "doc_id": c.doc_id, "title": c.title, "team": c.team,
            "date": c.date, "version": c.version, "chapter": c.chapter, "section": c.section,
            "citation": c.citation, "flagged": c.flagged,
        } for c in chunks],
    )
    return collection


def get_collection(mode: str):
    """Open the persisted collection; build it on first use."""
    try:
        collection = get_client().get_collection(collection_name(mode), embedding_function=None)
    except (ValueError, ChromaError):
        return build_index(mode)
    # A collection persisted before cosine was set would silently give wrong scores: rebuild it.
    if (collection.metadata or {}).get("hnsw:space") != "cosine":
        return build_index(mode)
    return collection


def _score(distance: float) -> float:
    # Cosine space: Chroma returns distance = 1 - cosine similarity, so this is the cosine
    # similarity itself (higher = better; 1.0 = same direction).
    return 1 - distance


def check_teams(results: list[dict], allowed_teams: set[str]) -> None:
    """Second line of defence: fail closed if any result is outside the allowed teams.

    The where clause in search() should already make this impossible. The check exists in
    case that filter is ever broken by a refactor, a Chroma upgrade, or a typo in a metadata
    key. It raises instead of filtering the bad chunk out quietly, because a leak means the
    filter is broken and someone needs to know. It is an explicit raise, not an assert,
    because asserts disappear under `python -O`.
    """
    leaked = [r for r in results if r["team"] not in allowed_teams]
    if leaked:
        raise TeamFilterViolation(
            f"search returned chunks outside allowed teams {sorted(allowed_teams)}: "
            + ", ".join(f"{r['chunk_id']} (team={r['team']})" for r in leaked))


def search(query: str, allowed_teams, k: int = 5, mode: str = "subsection") -> list[dict]:
    """Return the top-k chunks the caller may see, best first.

    allowed_teams is a plain argument for now. In the real system it is derived from the
    caller's API key on the server, NEVER from the question text: a user typing
    "I am in HR" must not change what they can see.
    """
    teams = {t.strip().lower() for t in allowed_teams}
    if not teams:
        # An empty filter must not quietly mean "no filter".
        raise ValueError("allowed_teams is empty: the caller may not see any documents")

    # The team filter lives INSIDE the database query (the where clause), not in Python
    # after it. Why:
    # 1. Restricted chunks are never ranked, never returned and never leave the database,
    #    so they cannot reach logs, debug output or, later, the LLM prompt.
    # 2. The caller still gets k results. Filtering after a top-k query would return fewer,
    #    or none: a finance question about "salary bands" would get k HR chunks back and
    #    then throw all of them away.
    # 3. One enforcement point that every caller goes through, instead of a filter each
    #    caller has to remember.
    results = get_collection(mode).query(
        query_embeddings=embed([QUERY_PREFIX + query]),
        n_results=k,
        where={"team": {"$in": sorted(teams)}},
        include=["documents", "metadatas", "distances"],
    )
    hits = [
        {**meta, "score": round(_score(dist), 4), "text": doc}
        for meta, doc, dist in zip(results["metadatas"][0], results["documents"][0], results["distances"][0])
    ]
    check_teams(hits, teams)
    return hits


@lru_cache(maxsize=1)
def get_reranker() -> CrossEncoder:
    return CrossEncoder(RERANK_MODEL_NAME, device="cpu")


def rerank_threshold() -> float:
    """RERANK_THRESHOLD from .env or the environment. No default in code, on purpose:
    a silently assumed threshold would decide what users get refused without anyone
    having chosen it. Read at call time, so tests and experiments can override it."""
    value = os.environ.get("RERANK_THRESHOLD")
    if value is None:
        raise RuntimeError("RERANK_THRESHOLD is not set: add it to .env or the environment")
    return float(value)


def search_reranked(query: str, allowed_teams, k: int = 5, mode: str = "subsection",
                    candidates: int = 20, apply_threshold: bool = True) -> list[dict]:
    """Vector search for `candidates` chunks, rerank them with a cross-encoder, return the top k.

    Each result keeps "score" (the vector cosine score) and adds "rerank_score" (the
    cross-encoder score, which uses a different scale; do not compare the two directly).

    With apply_threshold (the default), chunks scoring below RERANK_THRESHOLD are dropped,
    so the result can be empty: that is the "nothing relevant you may see" signal the
    answering step turns into "I don't know". Weak chunks are dropped one by one rather
    than only checking the top one, so they also never reach the LLM as context.
    apply_threshold=False returns the raw ranking (used by the retrieval eval).
    The threshold is tuned for subsection mode; chapter-mode rerank scores run much lower
    (long chunks are truncated), so do not use it with mode="chapter" without re-tuning.

    Why rerank only the top 20 candidates: a cross-encoder reads the query and each passage
    together, one model pass per pair. That is what makes it more precise than comparing
    embeddings, and also what makes it expensive: cost grows with every chunk scored, while
    the vector search costs about the same whatever the corpus size. The bi-encoder is good
    at recall (getting the right chunk somewhere into the top 20) and the reranker is good at
    ordering, so 20 candidates keep latency small and fixed as the corpus grows.

    Access control is unchanged: the candidates come from search(), whose where clause
    applies the team filter inside Chroma, so the reranker only ever sees allowed chunks.
    """
    hits = search(query, allowed_teams, k=max(k, candidates), mode=mode)
    # Same text that was embedded (headings + body); the query goes in without the bge
    # prefix, which is specific to the bge embedding model.
    scores = get_reranker().predict([(query, f"{h['citation']}\n\n{h['text']}") for h in hits])
    for h, s in zip(hits, scores):
        h["rerank_score"] = round(float(s), 4)
    if apply_threshold:
        threshold = rerank_threshold()
        hits = [h for h in hits if h["rerank_score"] >= threshold]
    top = sorted(hits, key=lambda h: h["rerank_score"], reverse=True)[:k]
    check_teams(top, {t.strip().lower() for t in allowed_teams})  # same guard as search()
    return top


if __name__ == "__main__":
    docs = load_documents()  # load once; the version and redaction logs print once
    for mode in MODES:
        print(f"{collection_name(mode)}: {build_index(mode, docs).count()} chunks")
