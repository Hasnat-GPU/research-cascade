"""Grounding verifier: decide whether one cited claim is ready for release.

RunIndex, IndexedChunk and ReviewerVerdict are shared definitions: import them from contracts.schemas.
"""
from grounding_verifier.verifier import check

__all__ = ["check"]
