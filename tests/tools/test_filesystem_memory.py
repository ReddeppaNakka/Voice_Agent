from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from nova.security.risk_levels import RiskLevel
from nova.tools.base import ToolContext
from nova.tools.filesystem import FileSystemTool
from nova.tools.memory_tool import MemoryTool


@dataclass
class FakeMemory:
    id: int
    content: str
    category: str = "fact"
    importance: float = 0.5
    created_at: str = "2026-08-25T10:00:00"
    source: str = "voice"


class FakeMemoryStore:
    def __init__(self):
        self.items: list[FakeMemory] = []

    def remember(self, content, category="fact", importance=0.5, source=None):
        if any(m.content == content for m in self.items):
            return None
        m = FakeMemory(len(self.items) + 1, content, category, importance, f"2026-08-25T10:0{len(self.items)}:00", source or "")
        self.items.append(m)
        return m

    def recall(self, query, top_k=5):
        return [m for m in self.items if any(w in m.content.lower() for w in query.lower().split())][:top_k]

    def forget(self, memory_id=None, query=None):
        before = len(self.items)
        if memory_id is not None:
            self.items = [m for m in self.items if m.id != memory_id]
        elif query:
            self.items = [m for m in self.items if query.lower() not in m.content.lower()]
        return before - len(self.items)

    def list_all(self):
        return list(self.items)

    def describe(self):
        return f"{len(self.items)} memories"


class FakeRAG:
    def __init__(self, root: Path):
        self.root = root

    def find_files(self, query, roots=None, limit=10):
        return [p for p in self.root.rglob("*") if p.is_file() and query.lower() in p.name.lower()][:limit]

    def summarize_source(self, path):
        @dataclass
        class Doc:
            path: Path
            title: str
            text: str

        return Doc(Path(path), Path(path).stem, Path(path).read_text(encoding="utf-8"))


def test_filesystem_find_read_create_delete(container, tmp_path):
    docs = tmp_path / "data" / "documents"
    docs.mkdir(parents=True)
    (docs / "resume.txt").write_text("Uday - Python developer, 5 years.", encoding="utf-8")
    container.__dict__["rag"] = FakeRAG(docs)
    tool = FileSystemTool(container.config)

    found = tool.execute({"action": "find", "query": "resume"}, ToolContext(container, "find my resume"))
    assert found.success and found.data["count"] == 1 and found.data["files"][0].endswith("resume.txt")

    read = tool.execute({"action": "read", "path": str(docs / "resume.txt")}, ToolContext(container, ""))
    assert read.success and "Python developer" in read.data["content"]

    listing = tool.execute({"action": "list", "path": str(docs)}, ToolContext(container, ""))
    assert listing.success and listing.data["count"] == 1

    container.llm.provider.add_rule("Summarise this document", "It is a resume. Uday is a Python developer. Five years of experience.")
    summ = tool.execute({"action": "summarize", "path": str(docs / "resume.txt")}, ToolContext(container, ""))
    assert summ.success and "resume" in summ.output and summ.citations == [str((docs / "resume.txt").resolve())]

    assert tool.effective_risk({"action": "create"}) == RiskLevel.MEDIUM
    created = tool.execute({"action": "create", "path": str(docs / "ideas.txt"), "content": "hello"}, ToolContext(container, ""))
    assert created.success and (docs / "ideas.txt").read_text() == "hello"
    assert not tool.execute({"action": "create", "path": str(docs / "ideas.txt"), "content": "x"}, ToolContext(container, "")).success

    # delete escalation + confirmation impact
    big = docs / "big"
    big.mkdir()
    for i in range(12):
        (big / f"f{i}.txt").write_text("x")
    assert tool.effective_risk({"action": "delete", "path": str(docs / "ideas.txt")}) == RiskLevel.HIGH
    assert tool.effective_risk({"action": "delete", "path": str(big)}) == RiskLevel.CRITICAL
    req = tool.confirmation_request({"action": "delete", "path": str(big)})
    assert req is not None and "12 files" in req.summary and req.risk == RiskLevel.CRITICAL and "f0.txt" in req.impact
    dele = tool.execute({"action": "delete", "path": str(big)}, ToolContext(container, ""))
    assert dele.success and dele.data["count"] == 12 and not big.exists()


def test_filesystem_sandbox_violation(container, tmp_path):
    tool = FileSystemTool(container.config)
    outside = Path(tmp_path.anchor) / "Windows" / "System32" / "drivers" / "etc" / "hosts"
    container.config.security.denied_paths.append(tmp_path / "secret")
    res = tool.execute({"action": "read", "path": str(outside)}, ToolContext(container, ""))
    assert res.success is False and res.data.get("sandbox_violation")
    ssh = Path.home() / ".ssh" / "id_rsa"
    res2 = tool.execute({"action": "delete", "path": str(ssh)}, ToolContext(container, ""))
    assert res2.success is False and res2.data.get("sandbox_violation")
    assert tool.effective_risk({"action": "delete", "path": str(ssh)}) == RiskLevel.HIGH


def test_memory_tool(container):
    container.__dict__["memory"] = FakeMemoryStore()
    tool = MemoryTool()
    r = tool.execute({"action": "remember", "content": "remember that my sister's birthday is on 12 March"}, ToolContext(container, ""))
    assert r.success and r.data["stored"] and r.data["memory"]["content"].startswith("my sister")
    tool.execute({"action": "remember", "content": "I prefer tea over coffee", "category": "preference"}, ToolContext(container, ""))
    dup = tool.execute({"action": "remember", "content": "I prefer tea over coffee"}, ToolContext(container, ""))
    assert dup.success and dup.data["stored"] is False

    rec = tool.execute({"action": "recall", "content": "what do you remember about my sister"}, ToolContext(container, ""))
    assert rec.success and rec.data["count"] == 1 and "12 March" in rec.output

    lst = tool.execute({"action": "list"}, ToolContext(container, ""))
    assert lst.data["count"] == 2

    forgot = tool.execute({"action": "forget"}, ToolContext(container, ""))  # most recent
    assert forgot.success and "tea" in forgot.output
    assert tool.execute({"action": "list"}, ToolContext(container, "")).data["count"] == 1
    assert tool.execute({"action": "forget", "content": "sister"}, ToolContext(container, "")).success
    assert tool.execute({"action": "forget"}, ToolContext(container, "")).success is False
