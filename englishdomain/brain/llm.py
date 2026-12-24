"""Optional LLM adapters (stdlib urllib only). Every failure raises LLMError; nothing here is ever required."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

try:
    from ..contracts import LLMError
except ImportError:                                  # pragma: no cover - contract file is always created first
    class LLMError(Exception):
        pass


def _http_json(url: str, payload: dict, headers: dict, timeout: float = 60.0, retries: int = 1) -> dict:
    """POST JSON, return parsed JSON. One retry on transient errors (5xx / 429 / network)."""
    body = json.dumps(payload).encode("utf-8")
    hdr = {"Content-Type": "application/json", **headers}
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=body, headers=hdr, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            last = e
        if attempt < retries:
            time.sleep(0.5)
    raise LLMError(f"LLM request failed: {last}")


class NullLLM:
    """The 'no AI' LLM: available=False; complete() always raises so callers use their heuristics."""
    name = "none"
    available = False

    def complete(self, prompt: str, system: str = "", max_tokens: int = 800, json_mode: bool = False) -> str:
        raise LLMError("no LLM configured")


class OllamaLLM:
    """Local Ollama server: EDF_OLLAMA_URL (default http://localhost:11434), model EDF_OLLAMA_MODEL."""

    def __init__(self, url: str = "", model: str = "", timeout: float = 120.0):
        self.url = (url or os.environ.get("EDF_OLLAMA_URL") or "http://localhost:11434").rstrip("/")
        self.model = model or os.environ.get("EDF_OLLAMA_MODEL", "")
        self.timeout = timeout
        self.name = f"ollama:{self.model or '?'}"
        self.available = bool(self.model)

    def complete(self, prompt: str, system: str = "", max_tokens: int = 800, json_mode: bool = False) -> str:
        if not self.available:
            raise LLMError("EDF_OLLAMA_MODEL is not set")
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        payload = {"model": self.model, "messages": msgs, "stream": False, "options": {"num_predict": max_tokens}}
        if json_mode:
            payload["format"] = "json"
        data = _http_json(self.url + "/api/chat", payload, {}, self.timeout)
        try:
            return str(data["message"]["content"])
        except (KeyError, TypeError):
            raise LLMError("unexpected Ollama response") from None


class OpenAICompatLLM:
    """Any OpenAI-compatible endpoint: EDF_LLM_BASE_URL, key EDF_LLM_API_KEY, model EDF_LLM_MODEL."""

    def __init__(self, base_url: str = "", api_key: str = "", model: str = "", timeout: float = 90.0):
        self.base = (base_url or os.environ.get("EDF_LLM_BASE_URL", "")).rstrip("/")
        self.key = api_key or os.environ.get("EDF_LLM_API_KEY", "")
        self.model = model or os.environ.get("EDF_LLM_MODEL", "gpt-4o-mini")
        self.timeout = timeout
        self.name = f"openai-compat:{self.model}"
        self.available = bool(self.base)

    def complete(self, prompt: str, system: str = "", max_tokens: int = 800, json_mode: bool = False) -> str:
        if not self.available:
            raise LLMError("EDF_LLM_BASE_URL is not set")
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        payload = {"model": self.model, "messages": msgs, "max_tokens": max_tokens}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        hdr = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        data = _http_json(self.base + "/chat/completions", payload, hdr, self.timeout)
        try:
            return str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError):
            raise LLMError("unexpected chat-completions response") from None


class AnthropicLLM:
    """Anthropic Messages API: key ANTHROPIC_API_KEY, model EDF_ANTHROPIC_MODEL."""

    def __init__(self, api_key: str = "", model: str = "", url: str = "", timeout: float = 90.0):
        self.key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self.model = model or os.environ.get("EDF_ANTHROPIC_MODEL", "claude-haiku-5-5")
        self.url = url or os.environ.get("EDF_ANTHROPIC_URL", "https://api.anthropic.com/v1/messages")
        self.timeout = timeout
        self.name = f"anthropic:{self.model}"
        self.available = bool(self.key)

    def complete(self, prompt: str, system: str = "", max_tokens: int = 800, json_mode: bool = False) -> str:
        if not self.available:
            raise LLMError("ANTHROPIC_API_KEY is not set")
        if json_mode:
            system = (system + "\n" if system else "") + "Reply with one valid JSON value and nothing else."
        payload = {"model": self.model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}
        if system:
            payload["system"] = system
        hdr = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        data = _http_json(self.url, payload, hdr, self.timeout)
        try:
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError, AttributeError):
            raise LLMError("unexpected Anthropic response") from None


def get_llm(name_or_none, cfg=None):
    """Build an LLM by name (none|ollama|openai|anthropic|auto). Never raises; unknown/unconfigured -> NullLLM."""
    n = (name_or_none or "").strip().lower() if isinstance(name_or_none, str) else ""
    if not isinstance(name_or_none, (str, type(None))):
        return name_or_none                           # already an LLM object
    try:
        if n in ("", "none", "null", "off", "no"):
            return NullLLM()
        if n == "auto":
            if os.environ.get("ANTHROPIC_API_KEY"):
                n = "anthropic"
            elif os.environ.get("EDF_LLM_BASE_URL"):
                n = "openai"
            elif os.environ.get("EDF_OLLAMA_MODEL"):
                n = "ollama"
            else:
                return NullLLM()
        timeout = float(getattr(cfg, "timeout", 0) or 0)
        kw = {"timeout": max(timeout, 60.0)} if timeout else {}
        if n == "ollama":
            llm = OllamaLLM(**kw)
        elif n in ("openai", "openai_compat", "openai-compat", "compat"):
            llm = OpenAICompatLLM(**kw)
        elif n in ("anthropic", "claude"):
            llm = AnthropicLLM(**kw)
        else:
            return NullLLM()
        return llm if llm.available else NullLLM()
    except Exception:                                 # noqa: BLE001 - fail soft by contract
        return NullLLM()


def test_connection(llm) -> tuple[bool, str]:
    """Tiny round-trip to show the user whether the LLM works. Returns (ok, human message)."""
    if llm is None or not getattr(llm, "available", False):
        return False, "No LLM configured: the Brain uses its built-in heuristics."
    try:
        out = llm.complete("Reply with the single word: ok", max_tokens=8)
    except LLMError as e:
        return False, f"{getattr(llm, 'name', 'LLM')} did not answer: {e}"
    except Exception as e:                            # noqa: BLE001
        return False, f"{getattr(llm, 'name', 'LLM')} failed: {e}"
    return (True, f"{llm.name} answered.") if out and out.strip() else (False, f"{llm.name} returned nothing.")
