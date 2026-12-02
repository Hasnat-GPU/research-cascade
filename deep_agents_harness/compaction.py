"""Keep whole anchored passages in bounded context. The database keeps every original."""
import re

from contracts.schemas import RunIndex, Claim
from contracts.prompt_prefixes import source_element


def compact(index: RunIndex, anchors, limit=12000):
    kept = []
    for anchor in dict.fromkeys(anchors):
        chunk = index.resolve(anchor)
        if chunk is None:
            continue
        passage = source_element(chunk.doc_id, f"{anchor} page {chunk.page_num}\n{chunk.evidence}")
        if len(passage) + 1 <= limit:
            kept.append(passage)
            limit -= len(passage) + 1
    return "\n".join(kept)


def ledger_matches(claim: Claim, index: RunIndex):
    chunks = [index.resolve(a) for a in claim.anchors]
    if not all(chunks):
        return False
    for doi in re.findall(r"10\.\d{4,9}/[^\s\"<>]+", claim.text, re.I):
        if not any(doi.rstrip(".,)") in chunk.evidence for chunk in chunks):
            return False
    return all(row.page_num == index.resolve(row.anchor).page_num for row in claim.numeric_rows)

