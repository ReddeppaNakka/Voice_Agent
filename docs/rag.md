# Local RAG

NOVA can answer questions from your own documents without sending them anywhere.

```
Document → loader → cleaning → chunker → embeddings → SQLite → retriever → LLM (+ citations)
```

## Indexing

```bash
nova --index ~/Documents/resume.pdf        # one file
nova --index ~/Documents/projects          # a folder, recursively
nova --index                               # every folder in rag.extra_document_dirs
```

or in the UI: **Documents → Add folder / Add file**. By voice: *"Index my documents folder."*

| Format | Loader |
|---|---|
| `.pdf` | pypdf |
| `.docx` | python-docx |
| `.txt`, `.md`, `.rst` | plain text |
| `.csv` | rows joined to text with headers |
| source code (`.py`, `.js`, `.ts`, `.java`, `.go`, `.rs`, `.c`, `.cpp`, `.cs`, `.html`, `.css`, `.json`, `.yaml`, `.toml`, `.sql`, `.sh`, …) | plain text |

Files larger than the loader limit are skipped with a note. Each file is stored in the
`documents` table (path, hash, size, modified time) and its chunks in `document_chunks` with
their vectors. Re-indexing an unchanged file is a no-op; changed files are replaced.

Chunking is paragraph-aware with `rag.chunk_size` (800 chars) and `rag.chunk_overlap` (120).

Every path is validated by `PathGuard`: only files inside `security.allowed_paths` (your home
directory by default) and outside `security.denied_paths` can be indexed.

## Asking

```
"What projects are in my resume?"
"Search my project documents for authentication."
"According to my notes, when is the deployment?"
"Summarize this PDF."             ← file assistant, works without indexing
```

The intent router sends document questions (`documents.query`) to `RAGService.context_for()`,
which retrieves the top `rag.top_k` chunks above `rag.min_score`, builds a bounded context, and
asks the LLM to answer *only* from it. The reply carries citations:

```
Answer:
Your resume lists three projects: a Task Manager (FastAPI + React), this Voice Agent, and a
sentiment-analysis pipeline.

Source:
resume.pdf
project_architecture.md
```

Spoken answers say the sources briefly; the UI shows them as chips under the message. If nothing
relevant is found NOVA says so rather than guessing.

## Finding files

`"Find my resume"`, `"Open the latest Python notes"` use `RAGService.find_files()` — a
sandboxed, name-based search across `rag.extra_document_dirs`, `data/documents` and common user
folders (Desktop, Documents, Downloads). Results are ranked by name similarity and recency and
capped so the search never crawls the whole disk.

## Status

`RAGService.status()` (shown in the Documents page and `nova --diagnostics`) reports document and
chunk counts, the embedder in use and the indexed folders.

## Embeddings

RAG reuses the memory `Embedder` (`memory.embedding_provider`). The `hash` default needs no
model; `ollama` with `nomic-embed-text` gives materially better retrieval for long documents.
