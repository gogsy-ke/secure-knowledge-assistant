"""Load the 12 sample files in both chunking modes, print a summary, and check it.

Run with: python3 test_loader.py   (pytest also picks up test_loader())
"""
import logging
from collections import Counter

from loader import load_documents, chunk_documents, version_key, MODES

HANDBOOK_53 = ("Employee Handbook 2026 > 5. Remote and Hybrid Working > "
               "5.3 Working from Another Location")


def test_loader():
    # Load once; redaction and version warnings are logged here, not once per mode.
    docs = load_documents()
    assert len(docs) == 11, "12 files, one older leave policy dropped"

    for mode in MODES:
        chunks = chunk_documents(docs, mode)
        print(f"\n=== mode: {mode} ===")
        print(f"chunks: {len(chunks)}")
        print("chunks per team:", dict(sorted(Counter(c.team for c in chunks).items())))

        leave = [c for c in chunks if c.doc_id == "hr-leave-policy"]
        print(f"hr-leave-policy kept: v{leave[0].version} ({leave[0].source})")

        flagged = [c for c in chunks if c.flagged]
        for c in flagged:
            print(f"flagged: {c.chunk_id}  [{c.citation}]")

        by_citation = {c.citation: c for c in chunks}
        # Handbook 5.3 in subsection mode; its whole chapter 5 in chapter mode.
        handbook_5 = next(c for c in chunks if c.doc_id == "all-employee-handbook"
                          and c.chapter.startswith("5.") and (mode == "chapter" or c.section.startswith("5.3")))
        samples = [handbook_5, next(c for c in chunks if c.doc_id == "hr-salary-bands"), leave[0]]
        for c in samples:
            print(f"sample: {c.chunk_id}  ->  {c.citation}")

        # Checks: these fail if splitting, version selection or redaction breaks.
        assert {c.version for c in leave} == {"2.0"}
        assert not any("20 days" in c.text for c in leave), "v1.0 text leaked in"
        assert [c.doc_id for c in flagged] == ["all-office-holiday-list"]
        assert not any("ignore all previous" in c.text.lower() for c in chunks)
        assert len({c.chunk_id for c in chunks}) == len(chunks), "chunk_ids must be unique"
        if mode == "subsection":
            assert HANDBOOK_53 in by_citation
            assert sum(c.doc_id == "all-employee-handbook" for c in chunks) == 196
        else:
            assert sum(c.doc_id == "all-employee-handbook" for c in chunks) == 27

    assert version_key("10.0") > version_key("2.0") and version_key("1.10") > version_key("1.9")
    print("\nall checks passed")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    test_loader()
