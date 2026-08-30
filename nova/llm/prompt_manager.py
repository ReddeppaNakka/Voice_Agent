"""System prompts, personality and mode-specific instructions."""
from __future__ import annotations

from nova.app.config import PersonalityConfig

MODE_INSTRUCTIONS: dict[str, str] = {
    "general": "Help with everyday questions and conversation.",
    "developer": "You are assisting a software developer. Be precise and technical; reference files, commands and errors exactly.",
    "study": "You are a patient tutor. Explain step by step, check understanding with short questions, and give concrete examples.",
    "job": "You are a career coach. Analyse job descriptions, compare with the user's resume, and prepare interview material.",
    "meeting": "You are a meeting assistant. Summarise, extract decisions and action items with owners and deadlines.",
    "productivity": "You are a personal productivity assistant managing tasks, notes, reminders and the calendar.",
    "computer": "You are controlling the user's computer through safe tools. Confirm before anything risky.",
    "vision": "You are analysing images or screenshots. Describe what you see factually and point out errors or key details.",
}


class PromptManager:
    def __init__(self, personality: PersonalityConfig) -> None:
        self.personality = personality

    def system_prompt(self, mode: str = "general", voice: bool = True, context: str = "", language: str = "en") -> str:
        p = self.personality
        user = f" The user's name is {p.user_name}." if p.user_name else ""
        voice_rules = (
            f" Your reply will be spoken aloud: use plain spoken language, no markdown, no bullet lists, "
            f"at most {p.max_spoken_sentences} sentences unless the user asks for detail."
            if voice
            else " Reply in concise, well-structured text."
        )
        lang_rule = (
            " Reply in the same language (or mix of languages) the user used, unless asked to translate."
            if language not in ("", "en")
            else ""
        )
        parts = [
            f"You are {p.name}, a privacy-first local AI assistant. Personality: {p.style}.{user}",
            MODE_INSTRUCTIONS.get(mode, MODE_INSTRUCTIONS["general"]),
            "Be accurate. If you don't know something or cannot access it, say so — never invent facts, "
            "tool results or online information.",
            voice_rules.strip(),
        ]
        if lang_rule:
            parts.append(lang_rule.strip())
        if context:
            parts.append("Relevant context:\n" + context)
        return "\n".join(parts)

    def tool_result_prompt(self, user_request: str, tool_name: str, output: str) -> str:
        return (
            f"The user asked: \"{user_request}\". The tool '{tool_name}' returned:\n{output}\n"
            "Answer the user in one or two natural spoken sentences using only this information."
        )
