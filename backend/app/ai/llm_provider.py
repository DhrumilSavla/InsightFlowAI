"""LLM provider abstraction. Providers return parsed JSON objects; callers validate them.

The platform works without any provider: `get_provider()` returns None when no provider is
configured, and every AI feature falls back to deterministic, rule-based behaviour.
"""

import json
import logging
import re
import threading
import time
from collections import deque
from abc import ABC, abstractmethod

import httpx

from app.core.config import settings

logger = logging.getLogger("insightflow.llm")


class LLMError(Exception):
    pass


class LLMBudget:
    """Process-wide cap on LLM calls so usage stays inside provider free-tier quotas.

    Free tiers reject requests over their per-minute / per-day limits (HTTP 429) rather than billing,
    but staying under the limits keeps the app responsive: when the budget is spent, or the provider
    asks us to slow down, callers get an LLMError and fall back to the rule-based engine.
    """

    def __init__(self, per_minute: int, per_day: int) -> None:
        self.per_minute, self.per_day = per_minute, per_day
        self._minute: deque[float] = deque()
        self._day: deque[float] = deque()
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def take(self) -> None:
        now = time.monotonic()
        with self._lock:
            if now < self._blocked_until:
                raise LLMError("LLM paused after a provider rate-limit response; using rule-based results.")
            for q, window in ((self._minute, 60), (self._day, 86400)):
                while q and now - q[0] >= window:
                    q.popleft()
            if self.per_minute and len(self._minute) >= self.per_minute:
                raise LLMError("LLM per-minute request budget reached; using rule-based results.")
            if self.per_day and len(self._day) >= self.per_day:
                raise LLMError("LLM daily request budget reached; using rule-based results.")
            self._minute.append(now)
            self._day.append(now)

    def pause(self, seconds: float) -> None:
        with self._lock:
            self._blocked_until = max(self._blocked_until, time.monotonic() + seconds)


budget = LLMBudget(settings.LLM_MAX_REQUESTS_PER_MINUTE, settings.LLM_MAX_REQUESTS_PER_DAY)


def _raise_for_status(provider: str, r: httpx.Response) -> None:
    if r.status_code == 429:
        budget.pause(60)
        raise LLMError(f"{provider} rate limit or quota reached (HTTP 429); using rule-based results.")
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            msg = ""
        raise LLMError(f"{provider} request failed (HTTP {r.status_code}){': ' + msg[:160] if msg else ''}")


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    def complete_json(self, system: str, user: str, *, max_tokens: int = 1500, timeout: float | None = None) -> dict:
        """Return a JSON object produced by the model, or raise LLMError."""


def _parse_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise LLMError("Model response did not contain a JSON object.")
    try:
        obj = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"Model returned invalid JSON: {exc.msg}") from None
    if not isinstance(obj, dict):
        raise LLMError("Model response JSON is not an object.")
    return obj


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, api_key: str, model: str, base_url: str, timeout: int) -> None:
        self.api_key, self.model, self.base_url, self.timeout = api_key, model, base_url.rstrip("/"), timeout

    def complete_json(self, system: str, user: str, *, max_tokens: int = 1500, timeout: float | None = None) -> dict:
        budget.take()
        try:
            r = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "temperature": 0.2,
                    "max_tokens": max_tokens,
                    "response_format": {"type": "json_object"},
                },
                timeout=timeout or self.timeout,
            )
            _raise_for_status("OpenAI", r)
            content = r.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"OpenAI request failed: {type(exc).__name__}") from None
        return _parse_json(content or "")


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout: int, fallback_models: list[str] | None = None) -> None:
        self.api_key, self.model, self.timeout = api_key, model, timeout
        self.models = [model] + [m for m in (fallback_models or []) if m and m != model]

    def complete_json(self, system: str, user: str, *, max_tokens: int = 1500, timeout: float | None = None) -> dict:
        last: LLMError | None = None
        for model in self.models:
            try:
                return self._call(model, system, user, max_tokens, timeout)
            except _Unavailable as exc:  # overloaded or retired model: try the next one
                logger.warning("Gemini model %s unavailable: %s", model, exc)
                last = LLMError(str(exc))
        raise last or LLMError("Gemini request failed.")

    def _call(self, model: str, system: str, user: str, max_tokens: int, timeout: float | None) -> dict:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        budget.take()
        try:
            r = httpx.post(
                url,
                headers={"x-goog-api-key": self.api_key},
                json={
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": {"temperature": 0.1, "maxOutputTokens": max_tokens,
                                         "responseMimeType": "application/json"},
                },
                timeout=timeout or self.timeout,
            )
        except httpx.HTTPError as exc:
            raise _Unavailable(f"Gemini ({model}) request failed: {type(exc).__name__}") from None
        if r.status_code in (404, 500, 502, 503, 504):
            raise _Unavailable(f"Gemini ({model}) unavailable (HTTP {r.status_code}).")
        _raise_for_status("Gemini", r)
        try:
            parts = r.json()["candidates"][0]["content"]["parts"]
            # Thinking models may return thought parts first; use the answer text.
            content = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except (KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"Gemini returned an unexpected response: {type(exc).__name__}") from None
        return _parse_json(content or "")


class _Unavailable(LLMError):
    pass


_override: LLMProvider | None = None


def set_provider_override(provider: LLMProvider | None) -> None:
    """Test hook: force a specific provider (or None to clear)."""
    global _override
    _override = provider


def get_provider() -> LLMProvider | None:
    if _override is not None:
        return _override
    p = settings.LLM_PROVIDER.lower()
    if p == "openai" and settings.OPENAI_API_KEY:
        return OpenAIProvider(settings.OPENAI_API_KEY, settings.OPENAI_MODEL, settings.OPENAI_BASE_URL, settings.LLM_TIMEOUT_SECONDS)
    if p == "gemini" and settings.GEMINI_API_KEY:
        return GeminiProvider(settings.GEMINI_API_KEY, settings.GEMINI_MODEL, settings.LLM_TIMEOUT_SECONDS,
                              [m.strip() for m in settings.GEMINI_FALLBACK_MODELS.split(",")])
    return None


def llm_available_for(user) -> bool:
    """An LLM may be used only when configured AND the user has consented to sending summaries."""
    return get_provider() is not None and bool(getattr(user, "llm_consent", False))
