"""Store size + similarity heuristic for title-level deduplication.

Threshold choice: Jaccard similarity >= 0.4 over lowercase alnum tokens of the
title. 0.4 is picked, not measured, as a first cut that catches obvious
rewordings ("billing-service database not migration-managed" vs
"billing-service database is outside migration coverage") while staying well clear of unrelated titles that happen to share a
handful of common words (e.g. two different "... not measured yet" titles).
A filing worker should still eyeball anything the heuristic surfaces — this is
a candidate list, not an automatic merge.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import common

SIMILARITY_THRESHOLD = 0.4


def _tokens(title: str) -> set:
    return set(t for t in re.split(r"[^a-z0-9]+", title.lower()) if t)


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _all_titles(shelf: Path):
    out = []
    for f in common.list_entry_files(shelf):
        meta, _ = common.parse_frontmatter(common.read_text(f))
        if meta and meta.get("title"):
            out.append((meta.get("id", f.name[:-3]), meta["title"], f.name))
    return out


def store_stats(target: Path):
    shelf = common.find_shelf_dir(target)
    if shelf is None:
        return None
    files = common.list_entry_files(shelf)
    n = len(files)
    total_bytes = 0
    total_words = 0
    counted = 0
    for f in files:
        total_bytes += f.stat().st_size
        text = common.read_text(f)
        _meta, body = common.parse_frontmatter(text)
        if body is not None:
            total_words += common.prose_words(body)
            counted += 1
    avg_words = round(total_words / counted) if counted else 0
    kb = round(total_bytes / 1024, 1)
    return {
        "shelf": str(shelf),
        "n_entries": n,
        "kb": kb,
        "avg_prose_words": avg_words,
    }


def run(target: Path, similar_title: str = None) -> int:
    st = store_stats(target)
    if st is None:
        print("no knowledge/ or context/ shelf found")
        return 1
    print(f"Measured {common.today_str()}: `entries/` = {st['n_entries']} files, "
          f"{st['kb']} KB, prose avg {st['avg_prose_words']} words.")

    if similar_title:
        shelf = common.find_shelf_dir(target)
        target_tokens = _tokens(similar_title)
        candidates = []
        for eid, title, fn in _all_titles(shelf):
            score = _jaccard(target_tokens, _tokens(title))
            if score >= SIMILARITY_THRESHOLD:
                candidates.append((score, eid, title, fn))
        candidates.sort(reverse=True)
        if candidates:
            print(f"\ncandidate duplicates for {similar_title!r} (Jaccard >= {SIMILARITY_THRESHOLD}):")
            for score, eid, title, fn in candidates:
                print(f"  {score:.2f}  {eid} — {title}  ({fn})")
        else:
            print(f"\nno candidate duplicates for {similar_title!r} "
                  f"(Jaccard >= {SIMILARITY_THRESHOLD})")
    return 0
