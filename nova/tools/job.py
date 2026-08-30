"""Job-search assistant tool (LOCAL, LLM-backed; resume text comes from the local RAG index)."""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from nova.llm.base import ChatMessage, GenerationOptions
from nova.llm.structured_output import StructuredOutputError, generate_structured
from nova.security.risk_levels import RiskLevel
from nova.tools.base import Tool, ToolContext, ToolResult


class JDAnalysis(BaseModel):
    title: str = ""
    seniority: str = Field(default="unknown", description="junior, mid, senior, lead ...")
    requirements: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    nice_to_have: list[str] = Field(default_factory=list)
    summary: str = ""


class ResumeComparison(BaseModel):
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    fit_score: float = Field(default=0.5, ge=0.0, le=1.0)
    advice: str = ""


class InterviewQuestions(BaseModel):
    questions: list[str] = Field(min_length=1, max_length=15)


class JobInput(BaseModel):
    action: Literal["analyze_jd", "compare_resume", "interview_questions", "track_application"] = "analyze_jd"
    job_description: str | None = Field(default=None, description="Full job description text.")
    role: str | None = None
    company: str | None = None
    status: str | None = Field(default=None, description="interested, applied, interview, offer, rejected")
    application_id: int | None = None
    list: bool = Field(default=False, description="For track_application: list applications instead of adding.")
    count: int = Field(default=5, ge=1, le=15)


class JobTool(Tool):
    name = "job"
    description = "Analyse job descriptions, compare them with your resume, practise interview questions and track applications."
    input_model = JobInput
    risk_level = RiskLevel.LOW
    modes = ("job", "general")
    examples = ("analyze this job description", "compare my resume with this data engineer role", "give me interview questions for a python backend role", "track my application to Infosys as applied")

    def __init__(self) -> None:
        self._last_jd: JDAnalysis | None = None

    def run(self, params: JobInput, ctx: ToolContext) -> ToolResult:  # type: ignore[override]
        return getattr(self, f"_{params.action}")(params, ctx)

    def _llm(self, ctx: ToolContext):  # noqa: ANN202
        return ctx.container.llm.provider

    def _jd_text(self, p: JobInput, ctx: ToolContext) -> str:
        text = (p.job_description or "").strip()
        if not text and len(ctx.user_request) > 120:
            text = ctx.user_request
        return text

    def _analyze_jd(self, p: JobInput, ctx: ToolContext) -> ToolResult:
        jd = self._jd_text(p, ctx)
        if not jd:
            return ToolResult.fail("Paste or read out the job description and I'll analyse it.", needs_clarification=True)
        try:
            analysis = generate_structured(self._llm(ctx), [ChatMessage("user", f"Analyse this job description. Extract title, seniority, requirements, skills, nice_to_have and a one-sentence summary.\n\n{jd[:6000]}")], JDAnalysis)
        except StructuredOutputError as e:
            return ToolResult.fail(f"I couldn't analyse that description. ({e})")
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"The local model isn't available right now. ({type(e).__name__})")
        self._last_jd = analysis
        ctx.extras["job_analysis"] = analysis.model_dump()
        skills = ", ".join(analysis.skills[:4]) or "no specific skills listed"
        spoken = f"This is a {analysis.seniority} {analysis.title or 'role'}. Key skills: {skills}. {analysis.summary}".strip()
        return ToolResult.ok(spoken, analysis=analysis.model_dump())

    def _resume_text(self, ctx: ToolContext, role_hint: str) -> tuple[str, list[str]]:
        try:
            chunks = ctx.container.rag.search(f"resume {role_hint} skills experience", top_k=6)
        except Exception:  # noqa: BLE001
            return "", []
        text = "\n".join(c.content for c in chunks)
        sources = sorted({str(c.path) for c in chunks})
        return text, sources

    def _compare_resume(self, p: JobInput, ctx: ToolContext) -> ToolResult:
        jd = self._jd_text(p, ctx)
        analysis = ctx.extras.get("job_analysis") or (self._last_jd.model_dump() if self._last_jd else None)
        if not jd and not analysis:
            return ToolResult.fail("Give me the job description first.", needs_clarification=True)
        resume, sources = self._resume_text(ctx, p.role or (analysis or {}).get("title", ""))
        if not resume.strip():
            return ToolResult.fail("I couldn't find your resume in the indexed documents. Put it in the documents folder and index it first.")
        prompt = f"Resume:\n{resume[:4000]}\n\nJob description:\n{jd[:3000] if jd else analysis}\n\nList matched_skills, missing_skills, a fit_score between 0 and 1 and one sentence of advice."
        try:
            cmp = generate_structured(self._llm(ctx), [ChatMessage("user", prompt)], ResumeComparison)
        except StructuredOutputError as e:
            return ToolResult.fail(f"I couldn't compare those. ({e})")
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"The local model isn't available right now. ({type(e).__name__})")
        missing = ", ".join(cmp.missing_skills[:4]) or "nothing major"
        spoken = f"You're about a {round(cmp.fit_score * 100)} percent match. Gaps: {missing}. {cmp.advice}".strip()
        res = ToolResult.ok(spoken, comparison=cmp.model_dump(), sources=sources)
        res.citations = sources
        return res

    def _interview_questions(self, p: JobInput, ctx: ToolContext) -> ToolResult:
        role = p.role or _role_from_request(ctx.user_request) or ((self._last_jd.title if self._last_jd else "") or "")
        if not role:
            return ToolResult.fail("Which role should I prepare questions for?", needs_clarification=True)
        try:
            qs = generate_structured(self._llm(ctx), [ChatMessage("user", f"Write {p.count} realistic interview questions for a {role} position, mixing technical and behavioural.")], InterviewQuestions)
        except StructuredOutputError as e:
            return ToolResult.fail(f"I couldn't generate questions. ({e})")
        except Exception as e:  # noqa: BLE001
            return ToolResult.fail(f"The local model isn't available right now. ({type(e).__name__})")
        questions = qs.questions[: p.count]
        return ToolResult.ok(f"Here are {len(questions)} questions for {role}. First: {questions[0]}", role=role, questions=questions)

    def _track_application(self, p: JobInput, ctx: ToolContext) -> ToolResult:
        repo = ctx.container.repos.jobs
        if p.list or (not p.company and not p.application_id):
            rows = repo.all(order="updated_at DESC", limit=50)
            if not rows:
                return ToolResult.ok("You're not tracking any applications yet.", applications=[])
            spoken = "; ".join(f"{r['company']} for {r['role']}, {r['status']}" for r in rows[:3])
            more = f", and {len(rows) - 3} more" if len(rows) > 3 else ""
            return ToolResult.ok(f"You're tracking {len(rows)} application{'s' if len(rows) != 1 else ''}: {spoken}{more}.", applications=rows)
        status = (p.status or "interested").lower()
        if p.application_id:
            row = repo.get(p.application_id)
            if not row:
                return ToolResult.fail("I couldn't find that application.")
            repo.set_status(row["id"], status)
            return ToolResult.ok(f"Updated {row['company']} to {status}.", application=repo.get(row["id"]))
        existing = repo.all("LOWER(company) = ?", ((p.company or "").lower(),), limit=5)
        if existing and (not p.role or existing[0]["role"].lower() == p.role.lower()):
            repo.set_status(existing[0]["id"], status)
            return ToolResult.ok(f"Updated your {existing[0]['company']} application to {status}.", application=repo.get(existing[0]["id"]))
        row_id = repo.add(p.company or "Unknown", p.role or "Unknown role", status)
        return ToolResult.ok(f"Tracking {p.company} for {p.role or 'the role'} as {status}.", application=repo.get(row_id))


def _role_from_request(text: str) -> str:
    m = re.search(r"(?:questions?|prep(?:are)?|practi[cs]e)\s+for\s+(?:a\s+|an\s+|the\s+)?(.+?)(?:\s+(?:role|position|job|interview))?\s*$", text or "", re.I)
    return m.group(1).strip(" ?.") if m else ""


__all__ = ["JobTool", "JobInput", "JDAnalysis", "ResumeComparison", "InterviewQuestions"]
