"""Source attribution for RAG answers."""
from __future__ import annotations

from nova.rag.retriever import RetrievedChunk


def format_citations(chunks: list[RetrievedChunk]) -> list[str]:
    """Unique file names ordered by the best score each file achieved."""
    best: dict[str, float] = {}
    for c in chunks:
        name = c.path.name
        if name not in best or c.score > best[name]:
            best[name] = c.score
    return [name for name, _ in sorted(best.items(), key=lambda kv: -kv[1])]


def render_answer_with_sources(answer: str, citations: list[str]) -> str:
    """Append a ``Sources:`` line to ``answer`` (unchanged when there are no citations)."""
    answer = (answer or "").rstrip()
    if not citations:
        return answer
    return f"{answer}\n\nSources: {', '.join(citations)}"


__all__ = ["format_citations", "render_answer_with_sources"]
