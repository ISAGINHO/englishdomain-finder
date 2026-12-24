"""Brain: the smart manager (bandit strategy, escalation ladder, optional AI director).

Public API: SmartEngine, get_llm. Imports nothing from the other subsystem packages at import time.
"""
from .engine import SmartEngine
from .llm import AnthropicLLM, NullLLM, OllamaLLM, OpenAICompatLLM, get_llm, test_connection

__all__ = ["SmartEngine", "get_llm", "test_connection", "NullLLM", "OllamaLLM", "OpenAICompatLLM", "AnthropicLLM"]
