"""Load local documents into plain text for indexing and summarisation.

Only the standard library plus ``pypdf`` (lazy) and ``python-docx`` (lazy, optional) are
used. Binary files and oversized files are refused with :class:`UnsupportedDocument`.
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable

DEFAULT_MAX_BYTES = 20 * 1024 * 1024

MIME_BY_EXTENSION: dict[str, str] = {
    ".txt": "text/plain", ".md": "text/markdown", ".markdown": "text/markdown", ".rst": "text/x-rst",
    ".py": "text/x-python", ".js": "text/javascript", ".ts": "text/typescript", ".json": "application/json",
    ".yaml": "application/yaml", ".yml": "application/yaml", ".csv": "text/csv", ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".html": "text/html", ".htm": "text/html", ".log": "text/plain", ".ini": "text/plain", ".toml": "text/plain",
}
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(MIME_BY_EXTENSION)


class UnsupportedDocument(ValueError):
    """The file cannot be loaded (unknown type, binary, too large, missing optional dependency)."""


@dataclass
class LoadedDocument:
    """Plain-text view of a file on disk."""

    path: Path
    title: str
    text: str
    mime: str

    @property
    def size(self) -> int:
        return len(self.text)


# ------------------------------------------------------------------ readers
def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    if _looks_binary(raw):
        raise UnsupportedDocument(f"{path.name} looks like a binary file")
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _looks_binary(raw: bytes, sample: int = 4096) -> bool:
    head = raw[:sample]
    if not head:
        return False
    if b"\x00" in head and head[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        return True
    text_chars = bytes(range(0x20, 0x7F)) + b"\n\r\t\b\f"
    non_text = sum(1 for b in head if b not in text_chars and b < 0x80)
    return non_text / len(head) > 0.30


def _load_plain(path: Path) -> str:
    return _read_text(path)


def _load_json(path: Path) -> str:
    text = _read_text(path)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text
    return json.dumps(data, indent=2, ensure_ascii=False)


def _load_csv(path: Path) -> str:
    text = _read_text(path)
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        return ""
    header = [h.strip() for h in rows[0]]
    lines: list[str] = []
    if len(rows) == 1:
        return ", ".join(header)
    for i, row in enumerate(rows[1:], start=1):
        pairs = [f"{header[j] if j < len(header) and header[j] else f'col{j + 1}'}: {cell.strip()}" for j, cell in enumerate(row) if cell.strip()]
        lines.append(f"Row {i}: " + "; ".join(pairs))
    return "\n".join(lines)


def _load_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:  # pragma: no cover
        raise UnsupportedDocument("PDF support needs pypdf (pip install pypdf)") from e
    try:
        reader = PdfReader(str(path))
        pages: list[str] = []
        for n, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"[Page {n}]\n{txt}")
    except Exception as e:  # noqa: BLE001
        raise UnsupportedDocument(f"could not read PDF {path.name}: {e}") from e
    return "\n\n".join(pages)


def _load_docx(path: Path) -> str:
    try:
        import docx  # type: ignore[import-not-found]
    except ImportError as e:
        raise UnsupportedDocument("Word documents need python-docx (pip install python-docx)") from e
    try:
        document = docx.Document(str(path))
    except Exception as e:  # noqa: BLE001
        raise UnsupportedDocument(f"could not read {path.name}: {e}") from e
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in getattr(document, "tables", []):
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n\n".join(parts)


class _HTMLText(HTMLParser):
    _SKIP = {"script", "style", "noscript", "head", "template"}
    _BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "pre", "blockquote", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip_depth = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip_depth += 1
        if tag == "title":
            self._in_title = True
        if tag in self._BLOCK:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        if tag == "title":
            self._in_title = False
        if tag in self._BLOCK:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._skip_depth == 0:
            self._chunks.append(data)

    def text(self) -> str:
        raw = "".join(self._chunks)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        out: list[str] = []
        for line in lines:
            if line or (out and out[-1]):
                out.append(line)
        return "\n".join(out).strip()


def _load_html(path: Path) -> tuple[str, str]:
    parser = _HTMLText()
    parser.feed(_read_text(path))
    parser.close()
    return parser.text(), parser.title.strip()


_LOADERS: dict[str, Callable[[Path], str]] = {
    ".txt": _load_plain, ".md": _load_plain, ".markdown": _load_plain, ".rst": _load_plain, ".log": _load_plain,
    ".ini": _load_plain, ".toml": _load_plain, ".py": _load_plain, ".js": _load_plain, ".ts": _load_plain,
    ".yaml": _load_plain, ".yml": _load_plain, ".json": _load_json, ".csv": _load_csv, ".pdf": _load_pdf,
    ".docx": _load_docx,
}


# ------------------------------------------------------------------ public API
def is_supported(path: Path | str) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_EXTENSIONS


def load_document(path: Path | str, max_bytes: int = DEFAULT_MAX_BYTES) -> LoadedDocument:
    """Read ``path`` into a :class:`LoadedDocument`; raises :class:`UnsupportedDocument` on refusal."""
    p = Path(path)
    if not p.is_file():
        raise UnsupportedDocument(f"{p} is not a file")
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedDocument(f"unsupported file type '{ext or p.name}'")
    size = p.stat().st_size
    if size > max_bytes:
        raise UnsupportedDocument(f"{p.name} is {size / 1_048_576:.1f} MB; limit is {max_bytes / 1_048_576:.0f} MB")
    mime = MIME_BY_EXTENSION[ext]
    title = p.stem
    if ext in (".html", ".htm"):
        text, html_title = _load_html(p)
        title = html_title or title
    else:
        text = _LOADERS[ext](p)
    if ext in (".md", ".markdown"):
        title = _markdown_title(text) or title
    return LoadedDocument(path=p, title=title, text=text.replace("\r\n", "\n").replace("\r", "\n"), mime=mime)


def _markdown_title(text: str) -> str | None:
    for line in text.splitlines()[:20]:
        if line.startswith("# "):
            return line[2:].strip() or None
    return None


__all__ = ["LoadedDocument", "UnsupportedDocument", "SUPPORTED_EXTENSIONS", "MIME_BY_EXTENSION", "DEFAULT_MAX_BYTES", "load_document", "is_supported"]
