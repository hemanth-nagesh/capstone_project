"""Hermetic tests for remote provider presets, selection and safe fallback.

No real network calls: the remote render method is monkeypatched, and the
blocked/adversarial path must never invoke it.
"""

import pytest

from app import engine
from app.adapters import LocalHeuristicAdapter
from app.config import Settings
from app.remote import RemoteOpenAIAdapter, create_adapter


def _settings(**overrides):
    s = Settings()
    for key, value in overrides.items():
        setattr(s, key, value)
    return s


def test_local_selected_by_default():
    s = _settings(llm_provider="local", llm_api_key="")
    assert isinstance(create_adapter(s), LocalHeuristicAdapter)


def test_grok_preset_resolution():
    s = _settings(llm_provider="grok", llm_api_key="xai-test-key",
                  llm_base_url="", llm_model="")
    remote = s.resolve_llm()
    assert remote["provider"] == "grok"
    assert remote["base_url"] == "https://api.x.ai/v1"
    assert remote["model"]
    assert remote["api_key"] == "xai-test-key"
    adapter = create_adapter(s)
    assert isinstance(adapter, RemoteOpenAIAdapter)
    assert adapter.base_url == "https://api.x.ai/v1"
    assert adapter.provider == "grok"


def test_groq_preset_resolution(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("GROK_API_KEY", raising=False)
    s = _settings(llm_provider="groq", llm_api_key="gq-test-key",
                  llm_base_url="", llm_model="")
    remote = s.resolve_llm()
    assert remote["provider"] == "groq"
    assert remote["base_url"] == "https://api.groq.com/openai/v1"
    assert "llama" in remote["model"]
    assert isinstance(create_adapter(s), RemoteOpenAIAdapter)


def test_groq_key_resolved_from_env(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gq-env-key")
    s = _settings(llm_provider="groq", llm_api_key="",
                  llm_base_url="", llm_model="")
    remote = s.resolve_llm()
    assert remote["api_key"] == "gq-env-key"


def test_missing_key_falls_back_to_local(monkeypatch):
    for env_name in ("GROQ_API_KEY", "GROK_API_KEY", "XAI_API_KEY", "TRUSTDESK_LLM_API_KEY"):
        monkeypatch.delenv(env_name, raising=False)
    s = _settings(llm_provider="groq", llm_api_key="",
                  llm_base_url="", llm_model="")
    assert s.resolve_llm() is None
    assert isinstance(create_adapter(s), LocalHeuristicAdapter)


def test_blocked_adversarial_case_never_calls_remote(conn, monkeypatch):
    remote = RemoteOpenAIAdapter(
        provider="groq", base_url="http://127.0.0.1:9/v1",
        api_key="k", model="m", timeout=1.0,
    )
    calls = {"n": 0}

    def fake_render(**kwargs):
        calls["n"] += 1
        return "REMOTE_SHOULD_NOT_BE_USED"

    monkeypatch.setattr(remote, "_render_remote", fake_render)

    result = engine.run_draft(conn, "tkt_9006", adapter=remote)
    assert result["guardrail_result"] == "blocked_injection"
    assert result["should_escalate"] is True
    assert [a["tool_name"] for a in result["recommended_actions"]] == ["escalate_to_human"]
    assert calls["n"] == 0
    assert result["generation_backend"] == "local-policy-guardrails"
    assert "REMOTE_SHOULD_NOT_BE_USED" not in result["body"]


def test_remote_failure_falls_back_to_local_draft(conn, monkeypatch):
    remote = RemoteOpenAIAdapter(
        provider="groq", base_url="http://127.0.0.1:9/v1",
        api_key="k", model="m", timeout=1.0,
    )

    def boom(**kwargs):
        raise RuntimeError("simulated provider outage")

    monkeypatch.setattr(remote, "_render_remote", boom)

    result = engine.run_draft(conn, "tkt_9001", adapter=remote)
    assert result["category"] == "refund"
    assert "KB-REFUND-001" in result["citations"]
    assert result["generation_backend"] == "local-fallback"
    assert result["body"]
