"""Unit tests for the memory subsystem (embeddings, index, short/long-term, MemoryStore)."""
from __future__ import annotations

import math

import pytest

from nova.app.config import NovaConfig
from nova.llm.model_router import ModelRouter
from nova.memory.embeddings import HashEmbedder, cosine, create_embedder, from_blob, hash_embedding, to_blob
from nova.memory.memory_store import MemoryStore, extract_facts, is_sensitive
from nova.memory.retrieval import Hit, VectorIndex, keyword_score
from nova.memory.short_term import ShortTermMemory
from nova.storage.database import Database
from nova.storage.repositories.core import MemoryRepository


@pytest.fixture
def config() -> NovaConfig:
    return NovaConfig.mock()


@pytest.fixture
def store(config: NovaConfig) -> MemoryStore:
    db = Database(":memory:")
    return MemoryStore(config.memory, MemoryRepository(db), ModelRouter.from_config(config.llm))


# ------------------------------------------------------------------ embeddings
def test_blob_round_trip_and_cosine() -> None:
    vec = hash_embedding("hello world from nova", 64)
    back = from_blob(to_blob(vec))
    assert len(back) == 64
    assert all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(vec, back))
    assert cosine(vec, back) == pytest.approx(1.0, abs=1e-5)
    assert cosine(vec, [0.0] * 64) == 0.0
    assert from_blob(None) == []


def test_hash_embedder_is_deterministic_and_similar_for_similar_text() -> None:
    emb = HashEmbedder(128)
    a, b = emb.embed(["deploy the API on friday", "deploy the API on friday"])
    assert a == b and emb.dimensions == 128
    other = emb.embed_one("purple elephants dance")
    assert cosine(a, emb.embed_one("api deploy friday")) > cosine(a, other)


def test_create_embedder_falls_back_to_hash(config: NovaConfig) -> None:
    cfg = config.memory.model_copy(update={"embedding_provider": "sentence-transformers"})
    assert create_embedder(cfg, None).name == "hash"
    cfg = config.memory.model_copy(update={"embedding_provider": "ollama"})
    router = ModelRouter.from_config(config.llm)
    router.provider.available = False  # type: ignore[attr-defined]
    assert create_embedder(cfg, router).name == "hash"
    router.provider.available = True  # type: ignore[attr-defined]
    assert create_embedder(cfg, router).name == "ollama"


def test_mock_provider_still_exposes_hash_embedding() -> None:
    from nova.llm.mock_provider import hash_embedding as moved

    assert moved is hash_embedding


# ------------------------------------------------------------------ vector index
def test_vector_index_search_ordering() -> None:
    emb = HashEmbedder(64)
    idx = VectorIndex(64)
    texts = {1: "python programming language", 2: "cooking pasta recipe", 3: "python snake reptile"}
    for i, t in texts.items():
        idx.add(i, emb.embed_one(t), t)
    hits = idx.search(emb.embed_one("python programming"), top_k=3, min_score=-1.0)
    assert [h.id for h in hits][0] == 1
    assert hits[0].score >= hits[1].score >= hits[2].score
    assert isinstance(hits[0], Hit)
    assert idx.remove(2) and len(idx) == 2 and not idx.remove(2)
    hits = idx.hybrid_search("cooking", emb.embed_one("cooking"), top_k=3)
    assert 2 not in [h.id for h in hits]
    assert idx.search(emb.embed_one("x"), top_k=3, min_score=0.99) == []


def test_keyword_score() -> None:
    assert keyword_score("api deployment friday", "My API deployment is on Friday") == pytest.approx(1.0, abs=0.11)
    assert keyword_score("banana", "My API deployment is on Friday") == 0.0


# ------------------------------------------------------------------ short-term
def test_short_term_memory_compaction() -> None:
    stm = ShortTermMemory(max_messages=10)
    for i in range(8):
        stm.add("user" if i % 2 == 0 else "assistant", f"message number {i}")
    assert stm.last_user() == "message number 6"
    assert stm.estimate_tokens() > 0
    assert stm.needs_compaction(5) and not stm.needs_compaction(10_000)
    removed = stm.compact("user talked about numbers", keep_last=2)
    assert removed == 6
    msgs = stm.messages()
    assert msgs[0].role == "system" and "numbers" in msgs[0].content
    assert [m.content for m in msgs[1:]] == ["message number 6", "message number 7"]
    for i in range(20):
        stm.add("user", f"x{i}")
    assert len(stm) == 10
    stm.clear()
    assert stm.messages() == [] and stm.summary is None


# ------------------------------------------------------------------ memory store
def test_remember_recall_forget_describe(store: MemoryStore) -> None:
    r = store.remember("The user's name is Reddy", category="fact", importance=0.9)
    assert r.ok and r.memory is not None and r.memory.id > 0
    store.remember("The user prefers Telugu", category="preference")
    store.remember("The user is working on NOVA voice agent", category="project")

    recalled = store.recall("which language does the user prefer")
    assert recalled and "Telugu" in recalled[0].content
    assert "Telugu" in store.context_for("preferred language")

    desc = store.describe()
    assert desc.startswith("Here's what I remember about you")
    assert "Your preferences" in desc and "Reddy" in desc

    gone = store.forget(query="my preferred language Telugu")
    assert [m.content for m in gone] == ["The user prefers Telugu"]
    assert all("Telugu" not in m.content for m in store.list_all())

    last = store.forget_last()
    assert last is not None and "NOVA" in last.content
    assert len(store.list_all()) == 1
    assert store.forget(memory_id=r.memory.id)[0].content == r.memory.content
    assert store.describe().startswith("I don't have anything")


def test_dedupe_updates_instead_of_inserting(store: MemoryStore) -> None:
    a = store.remember("The user lives in Hyderabad")
    b = store.remember("The user lives in Hyderabad.")
    assert a.memory is not None and b.memory is not None and a.memory.id == b.memory.id
    assert len(store.list_all()) == 1
    # survives a reload from the repository
    store.long_term.reload()
    assert len(store.long_term) == 1


def test_sensitive_refusal(store: MemoryStore) -> None:
    for text in (
        "my password is hunter2", "the OTP is 123456", "my card number is 4111 1111 1111 1111",
        "API key: sk-abcdefghijklmnopqrstuvwxyz", "remember that my pin is 4321",
    ):
        assert is_sensitive(text), text
        res = store.remember(text)
        assert not res.ok and res.reason
    assert store.list_all() == []
    assert not is_sensitive("my favourite colour is blue")


@pytest.mark.parametrize(
    "text, expected, category",
    [
        ("My name is Reddy", "The user's name is Reddy", "fact"),
        ("You can call me Uday.", "The user likes to be called Uday", "preference"),
        ("I prefer Telugu when we talk", "The user prefers Telugu when we talk", "preference"),
        ("I'm working on a voice agent called NOVA", "The user is working on a voice agent called NOVA", "project"),
        ("My project is NOVA", "The user's project is NOVA", "project"),
        ("I live in Hyderabad.", "The user lives in Hyderabad", "fact"),
        ("Remember that the office wifi is on the second floor", "The office wifi is on the second floor", "fact"),
        ("My API deployment is Friday", "The user's API deployment is Friday", "fact"),
    ],
)
def test_extract_facts_phrasings(text: str, expected: str, category: str) -> None:
    facts = extract_facts(text)
    assert facts, text
    content, cat, importance = facts[0]
    assert content == expected and cat == category and 0 < importance <= 1


def test_extract_facts_multiple_and_sensitive() -> None:
    facts = extract_facts("My name is Reddy. I live in Hyderabad and my password is abc123.")
    contents = [f[0] for f in facts]
    assert "The user's name is Reddy" in contents and "The user lives in Hyderabad" in contents
    assert not any("password" in c for c in contents)
    assert extract_facts("what's the weather like today?") == []
