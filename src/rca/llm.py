"""Thin Ollama wrapper for structured (JSON) reasoning.

Every call asks the model to return JSON and parses it defensively. If Ollama is
disabled (``OLLAMA_ENABLED=0``) or unreachable, callers receive ``None`` and are
expected to fall back to their deterministic statistical result, so the pipeline
never hard-depends on the LLM.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from rca.config import settings

_client = None
_unavailable_logged = False


def _get_client():
    global _client
    if _client is None:
        import ollama  # imported lazily so the dep is optional at import time

        _client = ollama.Client(host=settings.ollama_host)
    return _client


def available() -> bool:
    return bool(settings.ollama_enabled)


def _extract_json(text: str) -> Optional[dict]:
    """Pull the first JSON object out of a model response."""
    if not text:
        return None
    text = text.strip()
    # Strip ```json ... ``` fences if present.
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except Exception:
        pass
    # Fall back to the outermost {...} span.
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        try:
            return json.loads(text[start : end + 1])
        except Exception:
            return None
    return None


def reason_json(system: str, prompt: str, *, temperature: float = 0.1) -> Optional[dict]:
    """Send a chat prompt and return parsed JSON, or None on any failure."""
    global _unavailable_logged
    if not available():
        return None
    try:
        client = _get_client()
        resp = client.chat(
            model=settings.ollama_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            format="json",
            options={"temperature": temperature},
        )
        content = resp.get("message", {}).get("content", "")
        return _extract_json(content)
    except Exception as exc:  # pragma: no cover - network/runtime dependent
        if not _unavailable_logged:
            print(f"[llm] Ollama unavailable ({exc}); using statistical fallback.")
            _unavailable_logged = True
        return None


def summarize(system: str, prompt: str, *, temperature: float = 0.2) -> Optional[str]:
    """Free-text completion (used for the final human-readable explanation)."""
    if not available():
        return None
    try:
        client = _get_client()
        resp = client.chat(
            model=settings.ollama_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            options={"temperature": temperature},
        )
        return resp.get("message", {}).get("content", "").strip() or None
    except Exception:
        return None
