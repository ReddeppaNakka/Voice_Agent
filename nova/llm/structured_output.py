"""Extract and validate structured (JSON) output from LLM text. Never trust raw output."""
from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from nova.llm.base import ChatMessage, GenerationOptions, LLMProvider

T = TypeVar("T", bound=BaseModel)

_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.S)


class StructuredOutputError(ValueError):
    pass


def extract_json(text: str) -> Any:
    """Find the first JSON object/array in ``text`` (handles code fences and chatter)."""
    if not text:
        raise StructuredOutputError("empty response")
    candidates: list[str] = []
    m = _FENCE.search(text)
    if m:
        candidates.append(m.group(1))
    stripped = text.strip()
    candidates.append(stripped)
    # Balanced-brace scan for the first object.
    for opener, closer in (("{", "}"), ("[", "]")):
        start = stripped.find(opener)
        if start == -1:
            continue
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(stripped)):
            ch = stripped[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    candidates.append(stripped[start : i + 1])
                    break
    last_err: Exception | None = None
    for cand in candidates:
        try:
            return json.loads(cand)
        except json.JSONDecodeError as e:
            last_err = e
    raise StructuredOutputError(f"no valid JSON found: {last_err}")


def parse_model(text: str, model: type[T]) -> T:
    data = extract_json(text)
    if not isinstance(data, dict):
        raise StructuredOutputError(f"expected a JSON object, got {type(data).__name__}")
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise StructuredOutputError(str(e)) from e


def schema_instruction(model: type[BaseModel]) -> str:
    schema = model.model_json_schema()
    return (
        "Respond with ONLY a JSON object (no prose, no markdown) matching this JSON schema:\n"
        + json.dumps(schema, ensure_ascii=False)
    )


def generate_structured(
    provider: LLMProvider,
    messages: list[ChatMessage],
    model: type[T],
    options: GenerationOptions | None = None,
    retries: int = 1,
) -> T:
    """Ask the provider for JSON conforming to ``model``; retry with the error once."""
    opts = options or GenerationOptions()
    opts.json_mode = True
    if opts.temperature is None:
        opts.temperature = 0.0
    msgs = list(messages)
    if not any(m.role == "system" and "JSON schema" in m.content for m in msgs):
        msgs.insert(0, ChatMessage("system", schema_instruction(model)))
    last: Exception | None = None
    for attempt in range(retries + 1):
        resp = provider.chat(msgs, opts)
        try:
            return parse_model(resp.content, model)
        except StructuredOutputError as e:
            last = e
            msgs.append(ChatMessage("assistant", resp.content))
            msgs.append(ChatMessage("user", f"That was not valid. Error: {e}. Reply with only the corrected JSON."))
    raise StructuredOutputError(f"failed after {retries + 1} attempts: {last}")
