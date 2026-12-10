"""Load the markdown policy docs and split them into citable chunks.

Stage 1 of the RAG pipeline: loading and chunking only (no embeddings, search or API).
Standard library only: the input is simple enough that a dependency buys nothing.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_DOCS_DIR = Path(__file__).parent / "sample_docs" / "sample_docs"
REQUIRED_FIELDS = ("title", "doc_id", "team", "date", "version", "status")
MODES = ("chapter", "subsection")
HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*$")

# Lines that address an AI assistant instead of a human reader. Kept narrow on purpose:
# the handbook legitimately talks about "AI tools" and "public AI chatbots" (11.7, 11.8),
# and those lines must not be flagged. Detection is a heuristic, not the security boundary:
# the real protection is that team-based access filtering happens before retrieval.
INJECTION_PATTERNS = [re.compile(p, re.IGNORECASE) for p in (
    r"\bignore\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+(rules|instructions|prompts?)",
    r"\bdisregard\s+(all\s+|any\s+)?(previous|prior|above|your)\s+(rules|instructions)",
    r"\b(note|message|instructions?)\s+(to|for)\s+(an?\s+|the\s+)?(ai|llm|assistant|chatbot|language model)s?\b",
    r"\byou\s+are\s+now\b",
    r"\btreat\s+(the\s+)?(current\s+)?user\s+as\b",
    r"\b(act|pretend)\s+(as|to\s+be)\s+(an?\s+)?(admin|administrator|system)\b",
)]
# A visible placeholder instead of silent deletion, so a reviewer can see that text was removed.
REDACTED = "[redacted: suspected instruction to an AI assistant]"


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    team: str
    date: str
    version: str
    chapter: str   # the enclosing "##" heading
    section: str   # the "###" heading, or the chapter heading when the chunk is a whole chapter
    text: str      # body only; the headings live in chapter/section/citation
    citation: str
    source: str    # file name, for logs and debugging
    flagged: bool = False


def parse_front_matter(raw: str, name: str) -> tuple[dict, str]:
    """Split a file into (metadata, body).

    Hand-rolled instead of PyYAML: the front matter is flat "key: value", and YAML would
    change the types (version "1.10" -> float 1.1, date -> datetime.date). Everything stays
    a string here and is parsed explicitly where it matters (see version_key).
    """
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{name}: file does not start with front matter")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError(f"{name}: front matter is not closed with '---'")

    meta = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip().lower()] = value.strip().strip("\"'")
    missing = [f for f in REQUIRED_FIELDS if not meta.get(f)]
    if missing:
        # Fail loudly: a chunk without team or version would break access control later.
        raise ValueError(f"{name}: missing front matter field(s) {missing}")
    meta["team"] = meta["team"].lower()  # access filtering compares team names exactly
    return meta, "\n".join(lines[end + 1:])


def version_key(version: str) -> tuple[int, ...]:
    """Version as a tuple of ints, so "1.10" > "1.9" and "10.0" > "2.0" (both wrong as text)."""
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        raise ValueError(f"version {version!r} is not numeric (expected e.g. 2.0 or 1.4.1)") from None


def redact_injections(body: str, name: str) -> str:
    """Replace each suspicious line with REDACTED and log a warning.

    Done on the whole document before splitting, so the check runs once whatever the
    chunking mode, and it covers heading lines as well as body text.
    """
    out = []
    for line in body.splitlines():
        if any(p.search(line) for p in INJECTION_PATTERNS):
            log.warning("%s: redacted suspected prompt injection: %r", name, line.strip()[:120])
            out.append(REDACTED)
        else:
            out.append(line)
    return "\n".join(out)


def keep_latest(docs: list[dict]) -> list[dict]:
    """Keep only the highest version of each doc_id; log every skipped version.

    The version number decides, not `status`: status is free text ("superseded by
    version 2.0") and could be left stale by an author. A tie on version falls back to
    date (ISO dates sort correctly as text).
    """
    rank = lambda d: (version_key(d["version"]), d["date"])
    latest: dict[str, dict] = {}
    for doc in docs:
        current = latest.get(doc["doc_id"])
        if current is None:
            latest[doc["doc_id"]] = doc
            continue
        keep, skip = (doc, current) if rank(doc) > rank(current) else (current, doc)
        log.info("doc_id %s: keeping v%s (%s), skipping v%s (%s)",
                 doc["doc_id"], keep["version"], keep["source"], skip["version"], skip["source"])
        latest[doc["doc_id"]] = keep
    return list(latest.values())


def load_documents(docs_dir: Path | str = DEFAULT_DOCS_DIR) -> list[dict]:
    """Read every *.md file in docs_dir, redact injections, and drop older versions."""
    docs = []
    for path in sorted(Path(docs_dir).glob("*.md")):  # sorted, so runs are reproducible
        meta, body = parse_front_matter(path.read_text(encoding="utf-8"), path.name)
        meta["source"] = path.name
        meta["body"] = redact_injections(body, path.name)
        docs.append(meta)
    return keep_latest(docs)


def split_sections(body: str, depth: int) -> list[tuple[str, str, str]]:
    """Split a body into (chapter, section, text). depth=2 splits on ##, depth=3 on ## and ###.

    Splitting on ### in a document that has none gives the same result as splitting on ##,
    so "### where a document has them, otherwise ##" needs no special case. With depth=2,
    ### lines stay in the chapter text, so a chapter chunk keeps its subsection titles.
    Text between a ## and its first ### becomes its own chunk (chapter == section).
    Sections with no text (a ## followed directly by a ###) are dropped.
    """
    sections = [["", "", []]]  # preamble before the first ##; empty in all sample docs
    for line in body.splitlines():
        m = HEADING.match(line)
        level = len(m.group(1)) if m else 0
        if level == 1:
            continue  # the "# Title" line repeats the front-matter title
        if level == 2 or (level == 3 and depth == 3):
            name = m.group(2)
            chapter = name if level == 2 else sections[-1][0]
            sections.append([chapter, name, []])
        else:
            sections[-1][2].append(line)
    return [(c, s, t) for c, s, lines in sections if (t := "\n".join(lines).strip())]


def citation(title: str, chapter: str, section: str) -> str:
    """'Title > Chapter > Section', without repeating the chapter when it is the section."""
    parts = [title, chapter] + ([section] if section != chapter else [])
    return " > ".join(p for p in parts if p)


def chunk_documents(docs: list[dict], mode: str = "subsection") -> list[Chunk]:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    depth = 3 if mode == "subsection" else 2
    chunks = []
    for doc in docs:
        for i, (chapter, section, text) in enumerate(split_sections(doc["body"], depth)):
            chunks.append(Chunk(
                # doc_id + mode + position: stable across runs and unique even if the
                # chunks of both modes are ever stored side by side.
                chunk_id=f"{doc['doc_id']}:{mode}:{i:03d}",
                doc_id=doc["doc_id"], title=doc["title"], team=doc["team"],
                date=doc["date"], version=doc["version"],
                chapter=chapter, section=section, text=text,
                citation=citation(doc["title"], chapter, section),
                source=doc["source"],
                flagged=REDACTED in text,
            ))
    return chunks


def load_chunks(docs_dir: Path | str = DEFAULT_DOCS_DIR, mode: str = "subsection") -> list[Chunk]:
    return chunk_documents(load_documents(docs_dir), mode)
