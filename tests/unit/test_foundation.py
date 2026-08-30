from __future__ import annotations

import logging

from nova.agent.events import EventBus, EventType
from nova.app.config import NovaConfig, _env_overrides, load_config
from nova.llm.mock_provider import MockLLM
from nova.llm.streaming import StreamCollector, sentence_chunks
from nova.llm.structured_output import StructuredOutputError, extract_json, generate_structured
from nova.logging.logger import redact
from nova.security.confirmation import ConfirmationAnswer, parse_answer
from nova.security.permissions import PermissionManager
from nova.security.risk_levels import RiskLevel
from nova.storage.database import Database
from nova.storage.repositories import TaskRepository
from pydantic import BaseModel


def test_env_overrides_nested_and_coerced():
    env = {"NOVA_LLM__MODEL": "llama3", "NOVA_VAD__THRESHOLD": "0.02", "NOVA_ONLINE__ENABLED": "true", "NOVA_MODE": "developer", "OTHER": "x"}
    o = _env_overrides(env)
    assert o == {"llm": {"model": "llama3"}, "vad": {"threshold": 0.02}, "online": {"enabled": True}, "mode": "developer"}


def test_load_config_precedence(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("llm:\n  model: from-yaml\n  temperature: 0.1\n", encoding="utf-8")
    monkeypatch.setenv("NOVA_LLM__MODEL", "from-env")
    cfg = load_config(config_file=tmp_path / "config.yaml", overrides={"llm": {"temperature": 0.9}}, env_file=tmp_path / "nope.env")
    assert cfg.llm.model == "from-env" and cfg.llm.temperature == 0.9
    assert NovaConfig.mock().llm.provider == "mock"


def test_redaction():
    assert "hunter2" not in redact("password=hunter2 api_key: abcd1234efgh")
    assert "***" in redact("Authorization: Bearer abcdefghijklmnop")


def test_sentence_streaming_and_cancel():
    toks = iter(["Dr. Smith said hi. ", "Then he left!", " Really?", " Yes"])
    # "Dr." is not a boundary; "Really?" is too short on its own and merges with the tail.
    assert list(sentence_chunks(toks)) == ["Dr. Smith said hi.", "Then he left!", "Really? Yes"]
    got = []
    col = StreamCollector(on_sentence=got.append)
    col.consume(iter(["One sentence here. ", "Two sentence here."]))
    assert got == ["One sentence here.", "Two sentence here."]


def test_extract_json_variants():
    assert extract_json('Sure! ```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('prefix {"a": {"b": [1, 2]}} suffix') == {"a": {"b": [1, 2]}}
    try:
        extract_json("nothing here")
        assert False
    except StructuredOutputError:
        pass


class _Out(BaseModel):
    intent: str
    confidence: float


def test_generate_structured_retries_then_succeeds():
    llm = MockLLM()
    calls = {"n": 0}

    def respond(_):
        calls["n"] += 1
        return "not json" if calls["n"] == 1 else '{"intent": "x", "confidence": 0.9}'

    llm.add_rule("", respond)  # empty substring matches every message, including the retry
    from nova.llm.base import ChatMessage

    out = generate_structured(llm, [ChatMessage("user", "hello")], _Out, retries=1)
    assert out.intent == "x" and calls["n"] == 2


def test_permissions_and_confirmation_parsing():
    cfg = NovaConfig().security
    pm = PermissionManager(cfg, online_enabled=False)
    assert pm.check("calc", RiskLevel.LOW).needs_confirmation is False
    assert pm.check("fs", RiskLevel.HIGH).needs_confirmation is True
    assert pm.check("web", RiskLevel.LOW, requires_online=True).denied
    pm.grant_for_session("fs")
    assert pm.check("fs", RiskLevel.HIGH).needs_confirmation is False
    assert pm.check("fs", RiskLevel.CRITICAL).needs_confirmation is True  # never bypassed
    assert parse_answer("Yes, do it") == ConfirmationAnswer.YES
    assert parse_answer("No.") == ConfirmationAnswer.NO
    assert parse_answer("always allow") == ConfirmationAnswer.ALWAYS
    assert parse_answer("maybe") is None


def test_database_migrations_and_repos():
    db = Database(":memory:")
    assert db.version >= 1
    repo = TaskRepository(db)
    tid = repo.add("Finish API", priority="high", due_date="2026-08-26")
    assert repo.get(tid)["priority"] == "high"
    repo.update_fields(tid, status="done")
    assert repo.open_tasks() == []
    db.close()


def test_event_bus_isolates_bad_subscribers():
    bus = EventBus()
    seen = []
    bus.subscribe(lambda e: (_ for _ in ()).throw(RuntimeError("boom")))
    bus.subscribe(lambda e: seen.append(e.type), EventType.TOOL_START)
    bus.publish(EventType.TOOL_START, tool="x")
    bus.publish(EventType.SPEAKING)
    assert seen == [EventType.TOOL_START]
