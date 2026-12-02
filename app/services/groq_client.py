import json
import re
import time

from flask import current_app

from .settings_service import get_groq_key, get_groq_model


class AINotConfigured(RuntimeError):
    pass


class AIError(RuntimeError):
    pass


_MODEL_CACHE = {"key": None, "model": None, "at": 0.0, "models": []}
_MODEL_TTL = 600

PREFERRED_MODELS = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "qwen/qwen3-32b",
]


def is_configured() -> bool:
    return bool(get_groq_key())


def _client():
    key = get_groq_key()
    if not key:
        raise AINotConfigured("Groq API key is not configured. Add it in Settings.")
    from groq import Groq

    return Groq(api_key=key, timeout=60.0, max_retries=1)


def list_models() -> list[str]:
    client = _client()
    try:
        response = client.models.list()
    except Exception as exc:  # pragma: no cover - network dependent
        raise AIError(f"Could not list Groq models: {_safe_error(exc)}") from exc
    ids = [getattr(m, "id", "") for m in getattr(response, "data", [])]
    return sorted(i for i in ids if i)


def _usable_chat_models(models: list[str]) -> list[str]:
    skip = ("whisper", "tts", "guard", "prompt-guard", "embed", "distil")
    return [m for m in models if not any(s in m.lower() for s in skip)]


def resolve_model() -> str:
    configured = get_groq_model()
    if configured:
        return configured
    key = get_groq_key()
    now = time.time()
    if _MODEL_CACHE["key"] == key and now - _MODEL_CACHE["at"] < _MODEL_TTL:
        return _MODEL_CACHE["model"]
    models = _usable_chat_models(list_models())
    chosen = next((m for m in PREFERRED_MODELS if m in models), None)
    if not chosen and models:
        chosen = models[0]
    if not chosen:
        raise AIError("No usable Groq chat model is available for this account.")
    _MODEL_CACHE.update({"key": key, "model": chosen, "at": now, "models": models})
    current_app.logger.info("Groq model auto-selected: %s", chosen)
    return chosen


def _safe_error(exc: Exception) -> str:
    text = str(exc)
    key = get_groq_key()
    if key and key in text:
        text = text.replace(key, "***")
    text = re.sub(r"sk-[A-Za-z0-9_\-]+", "***", text)
    return text[:400]


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except ValueError:
                pass
    raise AIError("Groq returned a response that was not valid JSON.")


def complete_json(system: str, user: str, temperature: float = 0.2, max_tokens: int = 1800) -> dict:
    client = _client()
    model = resolve_model()
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    try:
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
    except Exception as exc:
        message = _safe_error(exc)
        current_app.logger.warning("Groq JSON call failed (%s); retrying without JSON mode", message)
        try:
            response = client.chat.completions.create(
                model=model, messages=messages, temperature=temperature, max_tokens=max_tokens
            )
        except Exception as exc2:
            raise AIError(f"Groq request failed: {_safe_error(exc2)}") from exc2
    content = response.choices[0].message.content if response.choices else ""
    return _parse_json(content)


def complete_text(system: str, user: str, temperature: float = 0.4, max_tokens: int = 900) -> str:
    client = _client()
    model = resolve_model()
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
    except Exception as exc:
        raise AIError(f"Groq request failed: {_safe_error(exc)}") from exc
    return (response.choices[0].message.content or "").strip()


def test_connection() -> dict:
    if not is_configured():
        return {"ok": False, "message": "No Groq API key configured.", "model": None, "models": []}
    try:
        models = list_models()
        model = resolve_model()
        result = complete_json(
            "You are a connectivity test. Respond only with JSON.",
            'Return exactly {"status": "ok"} as JSON.',
            max_tokens=50,
            temperature=0,
        )
        return {
            "ok": result.get("status") == "ok",
            "message": f"Connected. Chat model: {model}",
            "model": model,
            "models": models,
        }
    except (AIError, AINotConfigured) as exc:
        return {"ok": False, "message": str(exc), "model": None, "models": []}
    except Exception as exc:  # pragma: no cover - network dependent
        return {"ok": False, "message": _safe_error(exc), "model": None, "models": []}
