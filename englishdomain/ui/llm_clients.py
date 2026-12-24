"""Tiny optional AI helper clients (stdlib urllib only). The system works without AI.
Keys come from the environment or the session and are sent only to the chosen provider; they are never
written to disk, the database, logs or exports. Errors are redacted before they leave this module."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from ..contracts import LLMError
from .helpers import redact

PROVIDERS = ("none", "ollama", "openai", "anthropic")
LABELS = {"none": "None (default)", "ollama": "Ollama (local)", "openai": "OpenAI-compatible",
          "anthropic": "Anthropic"}
DEFAULTS = {"ollama": ("http://127.0.0.1:11434", "llama3.2"),
            "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
            "anthropic": ("https://api.anthropic.com", "claude-haiku-5-5")}
KEY_ENV = {"openai": ("EDF_LLM_API_KEY", "OPENAI_API_KEY"), "anthropic": ("EDF_LLM_API_KEY", "ANTHROPIC_API_KEY"),
           "ollama": ()}


def env_key(provider: str) -> str:
    """API key from the environment only (first match), '' if none."""
    for name in KEY_ENV.get(provider, ()):
        if os.environ.get(name):
            return os.environ[name]
    return ""


class NullLLM:
    name, available = "none", False

    def complete(self, prompt: str, system: str = "", max_tokens: int = 800, json_mode: bool = False) -> str:
        raise LLMError("No AI helper is configured.")


class _HttpLLM:
    name, available = "", True

    def __init__(self, url: str, model: str, key: str = "", timeout: float = 20.0):
        self.url, self.model, self._key, self.timeout = url.rstrip("/"), model, key, timeout

    def __repr__(self) -> str:                      # never show the key, even in debug output
        return f"<{self.name} model={self.model!r} url={self.url!r}>"

    def _post(self, path: str, body: dict, headers: dict) -> dict:
        req = urllib.request.Request(self.url + path, json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise LLMError(redact(f"{self.name}: HTTP {e.code}", (self._key,))) from None
        except Exception as e:                      # URLError, timeout, bad JSON ...
            raise LLMError(redact(f"{self.name}: {type(e).__name__}: {e}", (self._key,))) from None


class OllamaLLM(_HttpLLM):
    name = "ollama"

    def complete(self, prompt, system="", max_tokens=800, json_mode=False) -> str:
        body = {"model": self.model, "prompt": prompt, "system": system, "stream": False,
                "options": {"num_predict": max_tokens}}
        if json_mode:
            body["format"] = "json"
        return str(self._post("/api/generate", body, {}).get("response", ""))


class OpenAILLM(_HttpLLM):
    name = "openai"

    def complete(self, prompt, system="", max_tokens=800, json_mode=False) -> str:
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        body = {"model": self.model, "messages": msgs, "max_tokens": max_tokens}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = self._post("/chat/completions", body, {"Authorization": f"Bearer {self._key}"} if self._key else {})
        try:
            return str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError):
            raise LLMError("openai: unexpected response shape") from None


class AnthropicLLM(_HttpLLM):
    name = "anthropic"

    def complete(self, prompt, system="", max_tokens=800, json_mode=False) -> str:
        body = {"model": self.model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}
        if system:
            body["system"] = system
        data = self._post("/v1/messages", body, {"x-api-key": self._key, "anthropic-version": "2023-06-01"})
        try:
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError):
            raise LLMError("anthropic: unexpected response shape") from None


def make_llm(provider: str, url: str = "", model: str = "", key: str = "", timeout: float = 20.0):
    """Build the chosen helper. Unknown/'none' -> NullLLM. Key falls back to the environment."""
    if provider not in DEFAULTS:
        return NullLLM()
    d_url, d_model = DEFAULTS[provider]
    cls = {"ollama": OllamaLLM, "openai": OpenAILLM, "anthropic": AnthropicLLM}[provider]
    base = (url or d_url).rstrip("/")
    if provider == "anthropic" and base.endswith("/v1"):
        base = base[:-3]                            # path already carries /v1
    return cls(base, model or d_model, key or env_key(provider), timeout)


def test_connection(llm) -> tuple[bool, str]:
    """(ok, human message). Sends one tiny prompt; never raises, never echoes a key."""
    if not getattr(llm, "available", False):
        return True, "No AI helper selected. That is fine: the system works without AI."
    try:
        reply = llm.complete("Reply with the single word: ok", max_tokens=8)
    except LLMError as e:
        return False, f"Connection failed: {e}"
    except Exception as e:
        return False, f"Connection failed: {type(e).__name__}"
    return True, f"Connected to {llm.name} (model {llm.model}). Reply: {reply.strip()[:40] or '(empty)'}"
