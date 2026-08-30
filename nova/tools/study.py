"""Study assistant tool (LOCAL, LLM-backed): explain, quiz, grade, track progress."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.llm.base import ChatMessage, GenerationOptions
from nova.llm.structured_output import StructuredOutputError, generate_structured
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult
from nova.tools.dates import parse_when

QUIZ_KEY = "study_quiz"


class QuizQuestion(BaseModel):
    question: str
    answer: str
    hint: str = ""


class Quiz(BaseModel):
    topic: str
    questions: list[QuizQuestion] = Field(min_length=1, max_length=10)


class Grade(BaseModel):
    score: float = Field(ge=0.0, le=1.0, description="1.0 = fully correct")
    feedback: str
    correct: bool = False


_TOPIC_LEADING = re.compile(
    r"^(?:please\s+)?(?:can\s+you\s+)?(?:explain|teach\s+me|tell\s+me\s+about|quiz\s+me\s+on|quiz\s+me\s+about|test\s+me\s+on|"
    r"what\s+is|what\s+are|how\s+does|help\s+me\s+(?:understand|learn|study))\s+(?:the\s+)?", re.I,
)


def _topic(params_topic: str | None, request: str) -> str:
    t = (params_topic or _TOPIC_LEADING.sub("", request or "")).strip(" ?.!")
    return t


class StudyInput(BaseModel):
    action: Literal["explain", "quiz", "grade", "record", "weak_topics", "create_task"] = "explain"
    topic: str | None = None
    answer: str | None = Field(default=None, description="Your spoken answer to the current quiz question.")
    question_index: int = Field(default=0, ge=0)
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    level: str = Field(default="beginner", description="beginner, intermediate or advanced")
    when: str | None = Field(default=None, description="For create_task: when to study, e.g. 'tomorrow evening'.")


class StudyTool(Tool):
    name = "study"
    description = "Explains topics simply, quizzes you, grades your answers and tracks weak topics."
    input_model = StudyInput
    risk_level = RiskLevel.LOW
    modes = ("study", "general")
    examples = ("explain recursion like I'm a beginner", "quiz me on operating systems", "what are my weak topics", "add a study task for machine learning tomorrow evening")

    def __init__(self) -> None:
        self._last_quiz: dict[str, Any] | None = None

    def run(self, params: StudyInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        return getattr(self, f"_{params.action}")(params, ctx)

    def _llm(self, ctx: ToolContext):  # noqa: ANN202
        return ctx.container.llm.provider

    def _explain(self, p: StudyInput, ctx: ToolContext) -> ToolResult:
        topic = _topic(p.topic, ctx.user_request)
        if not topic:
            return ToolResult.fail("Which topic should I explain?", needs_clarification=True)
        messages = [
            ChatMessage("system", f"You are a patient tutor. Explain for a {p.level} in at most four short spoken sentences, with one concrete example. No markdown, no lists."),
            ChatMessage("user", f"Explain: {topic}"),
        ]
        try:
            resp = self._llm(ctx).chat(messages, GenerationOptions(temperature=0.3))
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"The local model isn't available right now. ({type(e).__name__})")
        text = " ".join(resp.content.split())
        return ToolResult.ok(text, topic=topic, level=p.level)

    def _quiz(self, p: StudyInput, ctx: ToolContext) -> ToolResult:
        topic = _topic(p.topic, ctx.user_request)
        if not topic:
            return ToolResult.fail("What topic should I quiz you on?", needs_clarification=True)
        messages = [ChatMessage("user", f"Create 3 short {p.level}-level quiz questions with concise model answers about: {topic}. Set topic to '{topic}'.")]
        try:
            quiz = generate_structured(self._llm(ctx), messages, Quiz, retries=1)
        except StructuredOutputError as e:
            return ToolResult.fail(f"I couldn't put a quiz together for {topic}. ({e})")
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"The local model isn't available right now. ({type(e).__name__})")
        state = {"topic": quiz.topic or topic, "questions": [q.model_dump() for q in quiz.questions], "index": 0, "scores": []}
        ctx.extras[QUIZ_KEY] = state
        self._last_quiz = state
        first = quiz.questions[0].question
        return ToolResult.ok(f"Okay, {len(quiz.questions)} questions on {state['topic']}. First one: {first}", quiz=state, question=first, question_index=0)

    def _grade(self, p: StudyInput, ctx: ToolContext) -> ToolResult:
        state = ctx.extras.get(QUIZ_KEY) or self._last_quiz
        if not state:
            return ToolResult.fail("There's no active quiz. Say quiz me on a topic first.")
        if not p.answer:
            return ToolResult.fail("What's your answer?", needs_clarification=True)
        idx = p.question_index if p.question_index else state.get("index", 0)
        questions = state["questions"]
        if idx >= len(questions):
            return ToolResult.fail("The quiz is already finished.")
        q = questions[idx]
        messages = [ChatMessage("user", f"Question: {q['question']}\nModel answer: {q['answer']}\nStudent answer: {p.answer}\nGrade the student answer: score between 0 and 1, correct true if score >= 0.7, one sentence of spoken feedback.")]
        try:
            grade = generate_structured(self._llm(ctx), messages, Grade, retries=1)
        except StructuredOutputError as e:
            return ToolResult.fail(f"I couldn't grade that. ({e})")
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"The local model isn't available right now. ({type(e).__name__})")
        state["scores"].append(grade.score)
        state["index"] = idx + 1
        ctx.extras[QUIZ_KEY] = state
        self._last_quiz = state
        finished = state["index"] >= len(questions)
        spoken = grade.feedback.strip()
        if finished:
            avg = sum(state["scores"]) / len(state["scores"])
            try:
                ctx.container.repos.study.record(state["topic"], avg, notes=f"quiz of {len(questions)} questions")
            except Exception:  # noqa: BLE001
                pass
            spoken += f" That's the end of the quiz. You scored {round(avg * 100)} percent on {state['topic']}."
        else:
            spoken += f" Next question: {questions[state['index']]['question']}"
        return ToolResult.ok(spoken, score=grade.score, correct=grade.correct, finished=finished, question_index=state["index"], quiz=state)

    def _record(self, p: StudyInput, ctx: ToolContext) -> ToolResult:
        topic = _topic(p.topic, ctx.user_request)
        if not topic or p.score is None:
            return ToolResult.fail("Tell me the topic and a score between 0 and 1.", needs_clarification=True)
        row_id = ctx.container.repos.study.record(topic, p.score)
        return ToolResult.ok(f"Recorded {round(p.score * 100)} percent for {topic}.", id=row_id, topic=topic, score=p.score)

    def _weak_topics(self, p: StudyInput, ctx: ToolContext) -> ToolResult:
        weak = ctx.container.repos.study.weak_topics()
        if not weak:
            return ToolResult.ok("No weak topics yet. Take a quiz and I'll track them.", topics=[])
        spoken = ", ".join(f"{w['topic']} at {round(float(w['avg_score']) * 100)} percent" for w in weak[:3])
        return ToolResult.ok(f"Your weakest topics are {spoken}.", topics=weak)

    def _create_task(self, p: StudyInput, ctx: ToolContext) -> ToolResult:
        topic = _topic(p.topic, ctx.user_request)
        if not topic:
            return ToolResult.fail("What should you study?", needs_clarification=True)
        parsed = parse_when(p.when) if p.when else parse_when(ctx.user_request)
        due = parsed.when.replace(microsecond=0).isoformat(timespec="seconds") if parsed else None
        row_id = ctx.container.repos.tasks.add(f"Study {topic}", priority="medium", due_date=due, source="study")
        when_text = f" for {parsed.when.strftime('%A')}" if parsed else ""
        return ToolResult.ok(f"Added a study task for {topic}{when_text}.", task_id=row_id, topic=topic, due=due)


__all__ = ["StudyTool", "StudyInput", "Quiz", "QuizQuestion", "Grade", "QUIZ_KEY"]
