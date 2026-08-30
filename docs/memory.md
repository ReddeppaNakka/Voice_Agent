# Memory

NOVA has two memory layers. Both are local; nothing is synced anywhere.

## Short-term memory

`nova.memory.short_term.ShortTermMemory` holds the current conversation: recent messages, the
detected language, the active mode and the last tool result. It is bounded by
`memory.max_short_term_messages` (30) and feeds the `ContextManager`, which compacts history to
`llm.context_token_budget` tokens before every LLM call:

1. keep the system prompt and the most recent turns verbatim;
2. summarise older turns into a rolling summary stored on the `conversations` row;
3. drop tool chatter that the model does not need.

Conversations and messages are persisted to `data/nova.db` (`conversations`, `messages` tables)
with session ids and timestamps, and a plain-text transcript is appended under `transcripts/`.

## Long-term memory

`nova.memory.long_term.LongTermMemory` stores durable facts about you:

| Field | Meaning |
|---|---|
| `content` | the fact, e.g. *"prefers dark mode"* |
| `category` | `fact`, `preference`, `project`, `goal`, `person`, `other` |
| `importance` | 0–1; higher values are retrieved first |
| `embedding` | vector for semantic search (stored as a BLOB) |
| `source` | `user` (explicit), `auto` (inferred), `meeting`, … |
| `created_at` / `updated_at` | |

Near-duplicates (cosine ≥ 0.92) update the existing row instead of creating a new one.

### Talking to it

```
"Remember that my API deployment is Friday."      → memory.add (+ offers a reminder)
"Remember that I prefer concise answers."         → preference
"What do you remember about me?"                  → lists memories by importance
"What do you know about my projects?"             → semantic search, category=project
"Forget that."                                    → deletes the most recent memory
"Forget my phone number."                         → finds and deletes matching memories
```

The memory page in the desktop UI lists, edits and deletes memories directly.

### Automatic memory

After each turn the orchestrator runs a small rule-based pass (`_auto_remember`) that captures
obvious self-disclosures (*"my name is …"*, *"I work at …"*, *"I'm learning …"*). It is
deliberately conservative: nothing that looks like a secret (passwords, tokens, card numbers,
OTPs) is ever stored, and every auto-memory is marked `source=auto` so you can review it.

### Retrieval

Before an LLM answer, `memory.search(query, top_k, min_similarity)` runs a hybrid search
(vector similarity + keyword overlap, boosted by importance) and injects the hits into the
system prompt as *"Things you know about the user"*. Only the top `memory.retrieval_top_k`
(5) above `memory.min_similarity` (0.25) are used, so the prompt stays small.

## Embeddings

`nova.memory.embeddings.Embedder` implementations:

| `memory.embedding_provider` | Needs | Notes |
|---|---|---|
| `hash` (default) | nothing | feature-hashed token n-grams, 256 dims; surprisingly good for short facts, zero setup |
| `ollama` | `ollama pull nomic-embed-text` | real semantic embeddings, still local |
| `sentence-transformers` | `pip install sentence-transformers` | downloads a small model once |

Vectors live in SQLite next to the row and are mirrored into an in-memory `VectorIndex`
(`nova.memory.retrieval`) with cosine similarity — no external vector database. The same
`Embedder` and `VectorIndex` are reused by RAG.

Changing the provider changes the vector space; NOVA re-embeds memories lazily on the next
`reload()`.

## Privacy controls

* `memory.enabled: false` disables both storage and retrieval.
* Memories are plain rows in `data/nova.db`; delete the file to wipe everything.
* Nothing is stored from meetings or documents unless a tool explicitly creates a memory.
