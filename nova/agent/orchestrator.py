"""The agent orchestrator — voice → understanding → action → response.

Responsibilities (nothing here touches Qt or hardware directly; it talks to the container):

1. receive user input (text, or audio via the recorder + transcriber)
2. understand intent (IntentRouter)
3. load context (memory, RAG, compacted history)
4. plan (Planner) and execute tools (Executor: permissions, confirmation, audit)
5. generate the response (deterministic tool output, RAG answer with citations, or
   streamed LLM chat)
6. speak it (Speaker, sentence by sentence) with barge-in support
"""
from __future__ import annotations

import datetime as dt
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Iterator

from nova.agent import intent_router as ir
from nova.agent.agent_state import AGENT_MODES, AgentState, Session
from nova.agent.context_manager import ContextManager
from nova.agent.events import EventType
from nova.agent.executor import Executor
from nova.agent.intent_router import Intent, IntentRouter
from nova.agent.planner import Plan, Planner, ToolCall
from nova.llm.base import GenerationOptions, LLMError, LLMUnavailable
from nova.llm.streaming import sentence_chunks
from nova.logging.logger import get_logger
from nova.security.confirmation import ConfirmationAnswer, parse_answer
from nova.tools.base import ToolContext, ToolResult

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.dependency_container import Container

log = get_logger(__name__)


@dataclass
class AgentResponse:
    text: str
    spoken_text: str
    intent: str
    confidence: float
    mode: str
    tool_results: list[ToolResult] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    cancelled: bool = False
    exit: bool = False
    language: str = "en"


class Orchestrator:
    def __init__(self, container: "Container") -> None:
        self.c = container
        cfg = container.config
        self.session = Session(mode=cfg.mode if cfg.mode in AGENT_MODES else "general")
        self.router = IntentRouter(container.tools, self._provider_or_none(), cfg.llm.model)
        self.planner = Planner()
        self.executor = Executor(container)
        self.context = ContextManager(container)
        self._lock = threading.RLock()
        self._pending_clarify: ToolCall | None = None
        self._transcript_path: Path | None = None
        self.barge_in_enabled = cfg.audio.backend != "mock"
        self._reminder_unsub = container.events.subscribe(self._on_reminder, EventType.REMINDER)
        self._ensure_conversation()

    # ------------------------------------------------------------------ setup helpers
    def _provider_or_none(self):
        try:
            return self.c.llm.provider
        except Exception as e:  # noqa: BLE001
            log.warning("LLM provider unavailable: %s", e)
            return None

    def _ensure_conversation(self) -> None:
        try:
            self.session.conversation_id = self.c.repos.conversations.start(self.session.session_id, self.session.mode)
        except Exception as e:  # noqa: BLE001
            log.warning("could not start conversation record: %s", e)

    def _transcript_file(self) -> Path:
        if self._transcript_path is None:
            self.c.config.paths.transcripts_dir.mkdir(parents=True, exist_ok=True)
            self._transcript_path = self.c.config.paths.transcripts_dir / f"{dt.datetime.now():%Y%m%d-%H%M%S}.txt"
        return self._transcript_path

    def _persist(self, role: str, content: str, intent: str | None = None) -> None:
        if self.session.conversation_id is not None:
            try:
                self.c.repos.conversations.add_message(self.session.conversation_id, role, content, self.session.language, intent)
            except Exception as e:  # noqa: BLE001
                log.debug("persist message failed: %s", e)
        try:
            with self._transcript_file().open("a", encoding="utf-8") as f:
                f.write(f"{'You' if role == 'user' else 'AI'}: {content}\n" + ("\n" if role != "user" else ""))
        except OSError as e:
            log.debug("transcript write failed: %s", e)

    # ------------------------------------------------------------------ public API
    @property
    def mode(self) -> str:
        return self.session.mode

    def set_mode(self, mode: str) -> bool:
        mode = mode.lower()
        if mode not in AGENT_MODES:
            return False
        self.session.mode = mode
        self.c.events.publish(EventType.MODE, mode=mode)
        log.info("mode=%s", mode)
        return True

    def interrupt(self) -> None:
        """Barge-in: stop speaking and cancel any streaming generation immediately."""
        self.c.state.request_cancel()
        try:
            self.c.speaker.stop()
        except Exception as e:  # noqa: BLE001
            log.debug("speaker stop failed: %s", e)
        self.c.events.publish(EventType.INTERRUPTED)

    def handle_text(self, text: str, voice: bool = True, speak: bool | None = None) -> AgentResponse:
        """Process one user utterance. ``speak`` defaults to ``voice``."""
        speak = voice if speak is None else speak
        with self._lock:
            self.c.state.clear_cancel()
            self.session.turn_count += 1
            text = text.strip()
            if not text:
                return AgentResponse("", "", ir.CHAT, 0.0, self.mode)
            self._persist("user", text)
            self.c.state.set(AgentState.THINKING)
            self.c.events.publish(EventType.UNDERSTANDING, text=text)

            try:
                response = self._handle(text, voice)
            except Exception as e:  # noqa: BLE001 - never crash the loop
                log.exception("turn failed")
                self.c.events.publish(EventType.ERROR, message=str(e))
                response = AgentResponse("Sorry, something went wrong handling that.", "Sorry, something went wrong handling that.", "error", 0.0, self.mode)

            if response.text:
                self._persist("assistant", response.text, response.intent)
            self.c.events.publish(EventType.RESPONSE, text=response.text, citations=response.citations, intent=response.intent)
            if speak and response.spoken_text and not response.cancelled and response.intent != ir.CHAT:
                self._speak(response.spoken_text)
            if not response.exit:
                self.c.state.set(AgentState.IDLE)
            return response

    # ------------------------------------------------------------------ core pipeline
    def _handle(self, text: str, voice: bool) -> AgentResponse:
        # A pending "is that right?" clarification takes precedence.
        if self._pending_clarify is not None:
            answer = parse_answer(text)
            call, self._pending_clarify = self._pending_clarify, None
            if answer in (ConfirmationAnswer.YES, ConfirmationAnswer.ALWAYS):
                return self._run_tools([call], Intent(intent=call.tool, confidence=1.0, parameters=call.params), text)
            if answer == ConfirmationAnswer.NO:
                return AgentResponse("Okay, never mind.", "Okay, never mind.", ir.CLARIFY, 1.0, self.mode)

        online = self.c.online.enabled and self.c.online.is_connected()
        intent = self.router.route(text, self.mode, online)
        self.c.events.publish(EventType.INTENT, intent=intent.intent, confidence=intent.confidence, source=intent.source)
        plan = self.planner.plan(intent, text)
        if plan.new_mode and plan.new_mode != self.mode and intent.intent != ir.MODE_SWITCH:
            self.set_mode(plan.new_mode)

        if plan.strategy == "control":
            return self._control(plan, text)
        if plan.strategy == "clarify":
            proposed = intent.parameters.get("proposed", "do that")
            self._pending_clarify = ToolCall(tool=proposed, params=intent.parameters.get("params", {}), summary=f"Running {proposed}")
            msg = f"I think you want me to use {proposed.replace('_', ' ')}. Is that right?"
            return AgentResponse(msg, msg, ir.CLARIFY, intent.confidence, self.mode)
        if plan.strategy == "memory_summary":
            msg = self.c.memory.describe()
            return AgentResponse(msg, msg, ir.MEMORY_QUERY, 1.0, self.mode)
        if plan.strategy == "rag_answer":
            return self._rag_answer(plan.query, text, voice)
        if plan.strategy == "tool_output":
            return self._run_tools(plan.calls, intent, text)
        return self._chat(text, intent, voice)

    def _control(self, plan: Plan, text: str) -> AgentResponse:
        intent = plan.intent
        if intent.intent == ir.STOP:
            self.interrupt()
            return AgentResponse("", "", ir.STOP, 1.0, self.mode, cancelled=True)
        if intent.intent == ir.EXIT:
            return AgentResponse("Goodbye!", "Goodbye!", ir.EXIT, 1.0, self.mode, exit=True)
        if intent.intent == ir.MODE_SWITCH and plan.new_mode:
            ok = self.set_mode(plan.new_mode)
            msg = f"Switched to {plan.new_mode} mode." if ok else f"I don't have a {plan.new_mode} mode."
            return AgentResponse(msg, msg, ir.MODE_SWITCH, 1.0, self.mode)
        if intent.intent in (ir.CONFIRM_YES, ir.CONFIRM_NO):
            msg = "There's nothing waiting for confirmation."
            return AgentResponse(msg, msg, intent.intent, 1.0, self.mode)
        return self._chat(text, intent, True)

    def _tool_context(self, text: str) -> ToolContext:
        return ToolContext(container=self.c, user_request=text, session_id=self.session.session_id, mode=self.mode, language=self.session.language)

    def _run_tools(self, calls: list[ToolCall], intent: Intent, text: str) -> AgentResponse:
        self.c.state.set(AgentState.EXECUTING)
        ctx = self._tool_context(text)
        results: list[ToolResult] = []
        outputs: list[str] = []
        citations: list[str] = []
        cancelled = False
        for call in calls:
            outcome = self.executor.execute(call, ctx)
            results.append(outcome.result)
            citations.extend(outcome.result.citations)
            if outcome.result.output:
                outputs.append(outcome.result.output)
            if outcome.cancelled or outcome.denied or not outcome.result.success:
                cancelled = outcome.cancelled
                break
        spoken = " ".join(o for o, r in zip(outputs, results) if r.speak) or " ".join(outputs)
        text_out = " ".join(outputs)
        if citations:
            text_out += "\n\nSources: " + ", ".join(dict.fromkeys(citations))
        self.c.short_term.add("user", text)
        if text_out:
            self.c.short_term.add("assistant", spoken or text_out)
        return AgentResponse(text_out, spoken, intent.intent, intent.confidence, self.mode, results, list(dict.fromkeys(citations)), cancelled=cancelled)

    def _rag_answer(self, query: str, text: str, voice: bool) -> AgentResponse:
        self.c.events.publish(EventType.TOOL_START, tool="documents", summary="Searching your documents")
        context, citations = self.context.rag_context(query)
        self.c.events.publish(EventType.TOOL_DONE, tool="documents", success=bool(context), output=f"{len(citations)} sources")
        if not context:
            msg = "I couldn't find anything about that in your documents. You can index a folder from the Documents page or with nova --index."
            return AgentResponse(msg, msg, ir.DOCUMENTS_QUERY, 1.0, self.mode)
        extra = "Answer ONLY from these document excerpts. If they don't contain the answer, say so.\n" + context
        answer = self._generate(text, voice, extra_context=extra)
        full = answer + ("\n\nSources: " + ", ".join(citations) if citations else "")
        return AgentResponse(full, answer, ir.DOCUMENTS_QUERY, 1.0, self.mode, citations=citations)

    def _chat(self, text: str, intent: Intent, voice: bool) -> AgentResponse:
        self._auto_remember(text)
        answer = self._generate(text, voice)
        return AgentResponse(answer, answer, ir.CHAT, intent.confidence, self.mode)

    # ------------------------------------------------------------------ generation & speech
    def _generate(self, text: str, voice: bool, extra_context: str = "") -> str:
        """Stream an LLM answer; sentences are spoken as they complete. Returns the full text."""
        provider = self.c.llm.provider
        messages = self.context.build(text, self.mode, self.session.language, voice, extra_context)
        options = GenerationOptions(model=self.c.llm.chat_model())
        cancel = self.c.state.cancel
        collected: list[str] = []

        def tokens() -> Iterator[str]:
            for tok in provider.stream(messages, options):
                if cancel.is_set():
                    return
                collected.append(tok)
                self.c.events.publish(EventType.RESPONSE_TOKEN, token=tok)
                yield tok

        try:
            with self.c.diagnostics.timer("llm.chat"):
                for sentence in sentence_chunks(tokens(), cancel=cancel):
                    self.c.events.publish(EventType.RESPONSE_SENTENCE, text=sentence)
                    if voice:
                        self._speak(sentence, streaming=True)
        except LLMUnavailable as e:
            log.warning("llm unavailable: %s", e)
            self.c.set_health("Ollama", "unavailable", str(e)[:80])
            return "Local AI model is not running. Start Ollama and try again."
        except LLMError as e:
            log.warning("llm error: %s", e)
            return f"The local model returned an error: {e}"
        answer = "".join(collected).strip()
        if cancel.is_set():
            answer = answer or "(interrupted)"
        self.c.short_term.add("user", text)
        if answer:
            self.c.short_term.add("assistant", answer)
        return answer

    def _speak(self, text: str, streaming: bool = False) -> None:
        if self.c.config.tts.engine == "none":
            return
        try:
            self.c.speaker.say(text)
            if self.barge_in_enabled and not streaming:
                self._watch_for_barge_in()
        except Exception as e:  # noqa: BLE001
            log.warning("speak failed: %s", e)
            self.c.events.publish(EventType.ERROR, message="Voice output failed. I can still show the response as text.")

    def _watch_for_barge_in(self) -> None:
        """While NOVA speaks, listen for 'stop'/'cancel' and cut playback immediately."""
        speaker = self.c.speaker

        def _watch() -> None:
            done = threading.Event()

            def _poll() -> None:
                while speaker.is_speaking and not done.is_set():
                    done.wait(0.1)
                done.set()

            threading.Thread(target=_poll, daemon=True).start()
            while speaker.is_speaking and not done.is_set():
                try:
                    clip = self.c.recorder.record(cancel=done)
                    if clip is None or not speaker.is_speaking:
                        continue
                    heard = self.c.transcriber.transcribe(clip).text
                except Exception:  # noqa: BLE001
                    return
                if heard and ir.normalize(heard) in ir.STOP_WORDS:
                    self.interrupt()
                    return

        threading.Thread(target=_watch, daemon=True, name="nova-barge-in").start()

    def _auto_remember(self, text: str) -> None:
        if not self.c.config.memory.enabled:
            return
        try:
            for content, category, importance in self.c.memory.extract_facts(text):
                self.c.memory.remember(content, category=category, importance=min(importance, 0.6), source="conversation")
        except Exception as e:  # noqa: BLE001
            log.debug("auto-remember failed: %s", e)

    def _on_reminder(self, event) -> None:
        text = event.payload.get("text", "")
        if text:
            self._speak(f"Reminder: {text}")

    # ------------------------------------------------------------------ voice loop
    def handle_voice_turn(self, fixed_duration: float | None = None) -> AgentResponse | None:
        """One listen → transcribe → respond cycle. Returns None when nothing was heard."""
        self.c.state.set(AgentState.LISTENING)
        self.c.events.publish(EventType.LISTENING)
        clip = self.c.recorder.record_fixed(fixed_duration) if fixed_duration else self.c.recorder.record(cancel=self.c.state.cancel)
        if clip is None:
            self.c.state.set(AgentState.IDLE)
            return None
        self.c.state.set(AgentState.TRANSCRIBING)
        self.c.events.publish(EventType.TRANSCRIBING)
        lang_cfg = self.c.config.whisper.language
        try:
            with self.c.diagnostics.timer("stt.total"):
                result = self.c.transcriber.transcribe(clip, None if lang_cfg == "auto" else lang_cfg)
        except Exception as e:  # noqa: BLE001
            self.c.state.set(AgentState.IDLE)
            self.c.events.publish(EventType.ERROR, message=f"Speech recognition is unavailable. {e}")
            self.c.set_health("Whisper", "unavailable", str(e)[:80])
            return AgentResponse("Speech recognition is unavailable.", "", "error", 0.0, self.mode)
        text = (result.text or "").strip()
        if not text:
            self.c.state.set(AgentState.IDLE)
            return None
        try:
            from nova.speech.language_detector import detect_language

            self.session.language = detect_language(text).code or result.language or "en"
        except Exception:  # noqa: BLE001
            self.session.language = result.language or "en"
        if self.c.config.wake_word.enabled:
            from nova.audio.wake_word import strip_wake_word

            text = strip_wake_word(text, self.c.config.wake_word.words) or text
        self.c.events.publish(EventType.TRANSCRIPT, text=text, language=self.session.language)
        return self.handle_text(text, voice=True)

    def run_voice_loop(self, once: bool = False, fixed_duration: float | None = None, on_response=None) -> None:
        cfg = self.c.config.wake_word
        while not self.c.state.cancel.is_set() or True:
            if self.c.state.state == AgentState.SHUTTING_DOWN:
                break
            if cfg.enabled and cfg.passive_mode:
                self.c.state.set(AgentState.PASSIVE)
                word = self.c.wake_word.listen(self.c.state.cancel)
                if word is None:
                    if self.c.state.state == AgentState.SHUTTING_DOWN:
                        break
                    continue
                self.c.events.publish(EventType.WAKE_WORD, word=word)
                self._speak("Yes?")
                self.c.speaker.wait(timeout=5)
                deadline = dt.datetime.now() + dt.timedelta(seconds=cfg.active_timeout_seconds)
                while dt.datetime.now() < deadline:
                    response = self.handle_voice_turn(fixed_duration)
                    if response is None:
                        break
                    if on_response:
                        on_response(response)
                    if response.exit:
                        return
                    self.c.speaker.wait(timeout=60)
                    deadline = dt.datetime.now() + dt.timedelta(seconds=cfg.active_timeout_seconds)
                if once:
                    return
                continue
            response = self.handle_voice_turn(fixed_duration)
            if response is not None and on_response:
                on_response(response)
            if response is not None and response.exit:
                return
            if response is not None:
                self.c.speaker.wait(timeout=120)
            if once:
                return

    def close(self) -> None:
        self._reminder_unsub()
        if self.session.conversation_id is not None:
            try:
                self.c.repos.conversations.end(self.session.conversation_id, self.c.short_term.summary)
            except Exception:  # noqa: BLE001
                pass
