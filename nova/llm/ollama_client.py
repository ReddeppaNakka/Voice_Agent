"""Ollama provider (LOCAL) using its HTTP API via httpx — no extra SDK required."""
from __future__ import annotations

import json
import time
from typing import Any, Iterator

import httpx

from nova.app.config import LLMConfig
from nova.llm.base import ChatMessage, GenerationOptions, LLMError, LLMProvider, LLMResponse, LLMUnavailable
from nova.logging.logger import get_logger

log = get_logger(__name__)


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, config: LLMConfig) -> None:
        self.config = config
        self.host = config.host.rstrip("/")
        self._client = httpx.Client(base_url=self.host, timeout=httpx.Timeout(config.timeout_seconds, connect=5.0))

    # ------------------------------------------------------------------ helpers
    def _payload(self, messages: list[ChatMessage], options: GenerationOptions | None, stream: bool) -> dict[str, Any]:
        opts = options or GenerationOptions()
        ollama_opts: dict[str, Any] = {
            "temperature": self.config.temperature if opts.temperature is None else opts.temperature,
            "num_ctx": opts.num_ctx or self.config.num_ctx,
        }
        if opts.max_tokens:
            ollama_opts["num_predict"] = opts.max_tokens
        if opts.stop:
            ollama_opts["stop"] = opts.stop
        payload: dict[str, Any] = {
            "model": opts.model or self.config.model,
            "messages": [m.to_dict() for m in messages],
            "stream": stream,
            "options": ollama_opts,
            "keep_alive": self.config.keep_alive,
        }
        if opts.json_mode:
            payload["format"] = "json"
        return payload

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        last: Exception | None = None
        for attempt in range(self.config.retries + 1):
            try:
                resp = self._client.request(method, path, **kwargs)
                if resp.status_code >= 500:
                    raise LLMError(f"Ollama server error {resp.status_code}: {resp.text[:200]}")
                if resp.status_code == 404:
                    raise LLMError(f"Ollama model not found. Try: ollama pull {self.config.model}")
                resp.raise_for_status()
                return resp
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                raise LLMUnavailable(f"Cannot reach Ollama at {self.host}. Is it running? ({e})") from e
            except (httpx.ReadTimeout, httpx.RemoteProtocolError, LLMError) as e:
                last = e
                if isinstance(e, LLMError) and "not found" in str(e):
                    raise
                log.warning("ollama request failed attempt=%s err=%s", attempt + 1, e)
                time.sleep(0.5 * (attempt + 1))
        raise LLMError(f"Ollama request failed after retries: {last}")

    # ------------------------------------------------------------------ interface
    def chat(self, messages: list[ChatMessage], options: GenerationOptions | None = None) -> LLMResponse:
        t0 = time.perf_counter()
        resp = self._request("POST", "/api/chat", json=self._payload(messages, options, stream=False))
        data = resp.json()
        return LLMResponse(
            content=(data.get("message") or {}).get("content", "").strip(),
            model=data.get("model", self.config.model),
            prompt_tokens=int(data.get("prompt_eval_count", 0) or 0),
            completion_tokens=int(data.get("eval_count", 0) or 0),
            latency_ms=(time.perf_counter() - t0) * 1000,
            raw=data,
        )

    def stream(self, messages: list[ChatMessage], options: GenerationOptions | None = None) -> Iterator[str]:
        payload = self._payload(messages, options, stream=True)
        try:
            with self._client.stream("POST", "/api/chat", json=payload) as resp:
                if resp.status_code == 404:
                    raise LLMError(f"Ollama model not found. Try: ollama pull {payload['model']}")
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    if "error" in chunk:
                        raise LLMError(chunk["error"])
                    tok = (chunk.get("message") or {}).get("content", "")
                    if tok:
                        yield tok
                    if chunk.get("done"):
                        break
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise LLMUnavailable(f"Cannot reach Ollama at {self.host}. Is it running? ({e})") from e
        except httpx.HTTPError as e:
            raise LLMError(f"Ollama stream failed: {e}") from e

    def is_available(self) -> bool:
        try:
            r = self._client.get("/api/tags", timeout=2.0)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    def list_models(self) -> list[str]:
        try:
            r = self._client.get("/api/tags", timeout=5.0)
            r.raise_for_status()
            return [m["name"] for m in r.json().get("models", [])]
        except httpx.HTTPError:
            return []

    def has_model(self, model: str) -> bool:
        names = self.list_models()
        return any(n == model or n.split(":")[0] == model for n in names)

    def embed(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        resp = self._request("POST", "/api/embed", json={"model": model or self.config.embedding_model, "input": texts})
        return resp.json().get("embeddings", [])

    def unload(self, model: str | None = None) -> None:
        try:
            self._client.post("/api/generate", json={"model": model or self.config.model, "keep_alive": 0}, timeout=5.0)
        except httpx.HTTPError:
            pass

    def close(self) -> None:
        self._client.close()
