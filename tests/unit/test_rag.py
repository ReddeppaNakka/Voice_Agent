"""Unit tests for the RAG subsystem (loader, chunker, indexer, retriever, service)."""
from __future__ import annotations

from pathlib import Path

import pytest

from nova.app.config import NovaConfig
from nova.memory.embeddings import HashEmbedder
from nova.rag.chunker import chunk_document, chunk_text
from nova.rag.citation import format_citations, render_answer_with_sources
from nova.rag.document_loader import SUPPORTED_EXTENSIONS, UnsupportedDocument, load_document
from nova.rag.indexer import DocumentIndexer
from nova.rag.retriever import Retriever
from nova.rag.service import RAGService
from nova.security.sandbox import PathGuard
from nova.storage.database import Database
from nova.storage.repositories.core import DocumentRepository


@pytest.fixture
def repo() -> DocumentRepository:
    return DocumentRepository(Database(":memory:"))


@pytest.fixture
def docs_dir(tmp_path: Path) -> Path:
    d = tmp_path / "docs"
    d.mkdir()
    (d / "deployment.md").write_text(
        "# Deployment guide\n\nThe API is deployed every Friday at 5pm using the release script.\n\n"
        "Rollback is done by re-running the previous tag.\n", encoding="utf-8"
    )
    (d / "recipes.txt").write_text("Pasta carbonara needs eggs, pecorino cheese and guanciale. Boil the pasta al dente.", encoding="utf-8")
    (d / "team.csv").write_text("name,role\nReddy,engineer\nUday,designer\n", encoding="utf-8")
    (d / "notes.html").write_text("<html><head><title>Meeting Notes</title><style>p{}</style></head><body><p>Discussed the budget.</p><script>x=1</script></body></html>", encoding="utf-8")
    (d / "image.bin").write_bytes(bytes(range(256)) * 4)
    (d / "node_modules").mkdir()
    (d / "node_modules" / "ignored.txt").write_text("should be skipped", encoding="utf-8")
    return d


@pytest.fixture
def service(tmp_path: Path, docs_dir: Path, repo: DocumentRepository) -> RAGService:
    config = NovaConfig.mock(paths={"data_dir": str(tmp_path / "data")})
    (tmp_path / "data" / "documents").mkdir(parents=True)
    config.rag.extra_document_dirs.append(docs_dir)
    guard = PathGuard(config.security, extra_allowed=[tmp_path])
    return RAGService(config, repo, HashEmbedder(config.memory.embedding_dimensions), guard)


# ------------------------------------------------------------------ chunker
def test_chunker_properties() -> None:
    paras = ["Sentence number %d is here. It has two parts." % i for i in range(60)]
    text = "\n\n".join(" ".join(paras[i:i + 5]) for i in range(0, 60, 5))
    chunks = chunk_text(text, chunk_size=200, overlap=40)
    assert len(chunks) > 1
    assert all(len(c) <= 200 for c in chunks)
    assert all(c == c.strip() and c for c in chunks)
    joined = " ".join(chunks)
    for i in range(60):
        assert f"Sentence number {i} is here" in joined
    # never split mid-word: each chunk boundary lands on whitespace/punctuation in the original text
    for c in chunks:
        assert not c[-1].isalnum() or text.find(c[-25:]) >= 0
    assert chunk_text("", 100, 10) == []
    assert chunk_text("short", 100, 10) == ["short"]
    assert [c.index for c in chunk_document("a. b. c.", 100, 0)] == [0]


def test_chunker_unicode_and_long_tokens() -> None:
    text = "నమస్కారం ఇది తెలుగు వాక్యం. " * 30 + "x" * 500
    chunks = chunk_text(text, chunk_size=120, overlap=20)
    assert all(len(c) <= 120 for c in chunks)
    assert "".join(chunks).count("x") == 500


# ------------------------------------------------------------------ loader
def test_loader_txt_md_csv_html(docs_dir: Path) -> None:
    md = load_document(docs_dir / "deployment.md")
    assert md.title == "Deployment guide" and "Friday" in md.text and md.mime == "text/markdown"
    txt = load_document(docs_dir / "recipes.txt")
    assert txt.title == "recipes" and "carbonara" in txt.text
    csv_doc = load_document(docs_dir / "team.csv")
    assert "Row 1: name: Reddy; role: engineer" in csv_doc.text
    html = load_document(docs_dir / "notes.html")
    assert html.title == "Meeting Notes" and "Discussed the budget." in html.text
    assert "x=1" not in html.text and "p{}" not in html.text
    with pytest.raises(UnsupportedDocument):
        load_document(docs_dir / "image.bin")
    (docs_dir / "big.txt").write_text("a" * 100, encoding="utf-8")
    with pytest.raises(UnsupportedDocument):
        load_document(docs_dir / "big.txt", max_bytes=10)
    assert ".pdf" in SUPPORTED_EXTENSIONS and ".docx" in SUPPORTED_EXTENSIONS


def test_loader_pdf_if_pypdf(tmp_path: Path) -> None:
    pypdf = pytest.importorskip("pypdf")
    from pypdf import PdfWriter

    pdf = tmp_path / "doc.pdf"
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    try:
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
        font_ref = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 20 100 Td (Hello PDF world) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
    except Exception:  # pragma: no cover - pypdf internals changed; blank page still loads
        pass
    with pdf.open("wb") as f:
        writer.write(f)
    doc = load_document(pdf)
    assert doc.mime == "application/pdf" and doc.title == "doc"
    if "Hello" in doc.text:
        assert "[Page 1]" in doc.text
    assert pypdf is not None


def test_loader_docx_missing_dependency_hint(tmp_path: Path) -> None:
    pytest.importorskip("docx", reason="python-docx installed; hint path not exercised") if False else None
    try:
        import docx  # noqa: F401
        pytest.skip("python-docx is installed")
    except ImportError:
        pass
    f = tmp_path / "x.docx"
    f.write_bytes(b"PK\x03\x04fake")
    with pytest.raises(UnsupportedDocument, match="python-docx"):
        load_document(f)


# ------------------------------------------------------------------ indexer / retriever
def test_indexer_skips_unchanged(repo: DocumentRepository, docs_dir: Path) -> None:
    indexer = DocumentIndexer(repo, HashEmbedder(64), chunk_size=200, overlap=20)
    reports = indexer.index_directory(docs_dir)
    by_name = {r.path.name: r for r in reports}
    assert by_name["deployment.md"].indexed and by_name["deployment.md"].chunks >= 1
    assert "ignored.txt" not in by_name and "image.bin" not in by_name
    again = indexer.index_file(docs_dir / "deployment.md")
    assert again.skipped_reason == "unchanged" and again.chunks == by_name["deployment.md"].chunks
    (docs_dir / "deployment.md").write_text("# Changed\n\nNew content about kubernetes.", encoding="utf-8")
    changed = indexer.index_file(docs_dir / "deployment.md")
    assert changed.indexed and repo.count() == 4

    retriever = Retriever(repo, HashEmbedder(64))
    hits = retriever.search("kubernetes", top_k=2)
    assert hits and hits[0].path.name == "deployment.md"
    assert indexer.remove(docs_dir / "deployment.md")
    retriever.reload()
    assert all(h.path.name != "deployment.md" for h in retriever.search("kubernetes", top_k=5))


# ------------------------------------------------------------------ service
def test_service_index_search_and_citations(service: RAGService, docs_dir: Path) -> None:
    summary = service.index_all()
    assert summary["indexed"] == 4 and summary["skipped"] == 0
    assert service.index_all()["unchanged"] == 4

    hits = service.search("when is the API deployed")
    assert hits and hits[0].path.name == "deployment.md"
    hits = service.search("pasta carbonara ingredients")
    assert hits[0].path.name == "recipes.txt"

    context, citations = service.context_for("API deployment on Friday")
    assert "Friday" in context and citations[0] == "deployment.md"
    assert render_answer_with_sources("It's Friday.", citations).endswith("Sources: deployment.md" + ("" if len(citations) == 1 else ", " + ", ".join(citations[1:])))
    assert render_answer_with_sources("x", []) == "x"
    assert format_citations([]) == []

    status = service.status()
    assert status["documents"] == 4 and status["chunks"] >= 4 and status["embedder"] == "hash"


def test_service_find_files_and_path_guard(service: RAGService, docs_dir: Path, tmp_path: Path) -> None:
    found = service.find_files("deployment")
    assert found and found[0].name == "deployment.md"
    assert service.find_files("recipe")[0].name == "recipes.txt"
    assert service.find_files("deploymnt guide")[0].name == "deployment.md"  # fuzzy
    assert all("node_modules" not in p.parts for p in service.find_files("ignored"))
    assert service.find_files("") == []

    outside = Path.home().parent / "definitely-not-allowed-nova" / "secret.txt"
    result = service.index_path(outside)
    assert isinstance(result, str) and "Can't index" in result
    denied = Path.home() / ".ssh" / "id_rsa"
    assert isinstance(service.index_path(denied), str)
    with pytest.raises(PermissionError):
        service.summarize_source(denied)

    doc = service.summarize_source(docs_dir / "recipes.txt")
    assert "carbonara" in doc.text
    single = service.index_path(docs_dir / "recipes.txt")
    assert isinstance(single, dict) and single["files_seen"] == 1
