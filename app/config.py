import os


def _bool(value: str, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() not in ("0", "false", "no", "off")


# OpenAI-compatible provider presets. Both xAI Grok and Groq expose
# /chat/completions using the OpenAI schema and a Bearer API key.
# Model ids are examples/defaults; override with TRUSTDESK_LLM_MODEL for the
# exact ids available in your provider console.
PROVIDER_PRESETS = {
    "grok": {
        "provider": "grok",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-4",
        "key_envs": ["GROK_API_KEY", "XAI_API_KEY", "TRUSTDESK_LLM_API_KEY"],
    },
    "xai": {
        "provider": "grok",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-4",
        "key_envs": ["GROK_API_KEY", "XAI_API_KEY", "TRUSTDESK_LLM_API_KEY"],
    },
    "groq": {
        "provider": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.3-70b-versatile",
        "key_envs": ["GROQ_API_KEY", "TRUSTDESK_LLM_API_KEY"],
    },
    # Any other OpenAI-compatible endpoint (OpenAI, Ollama, vLLM, Together, ...).
    "remote": {
        "provider": "remote",
        "base_url": "",
        "model": "",
        "key_envs": ["TRUSTDESK_LLM_API_KEY"],
    },
    "openai_compatible": {
        "provider": "remote",
        "base_url": "",
        "model": "",
        "key_envs": ["TRUSTDESK_LLM_API_KEY"],
    },
}


class Settings:
    def __init__(self) -> None:
        self.api_token = os.getenv("TRUSTDESK_API_TOKEN", "demo-token")
        self.db_path = os.getenv("TRUSTDESK_DB_PATH", "./trustdesk.db")
        self.require_auth = _bool(os.getenv("TRUSTDESK_REQUIRE_AUTH", "true"), True)

        self.llm_provider = os.getenv("TRUSTDESK_LLM_PROVIDER", "local").strip().lower()
        self.llm_base_url = os.getenv("TRUSTDESK_LLM_BASE_URL", "").strip()
        self.llm_api_key = os.getenv("TRUSTDESK_LLM_API_KEY", "").strip()
        self.llm_model = os.getenv("TRUSTDESK_LLM_MODEL", "").strip()
        self.llm_timeout = float(os.getenv("TRUSTDESK_LLM_TIMEOUT", "30") or "30")
        self.prompt_version = os.getenv("TRUSTDESK_PROMPT_VERSION", "local-rules-v1")

        self.retrieval_top_k = int(os.getenv("TRUSTDESK_RETRIEVAL_TOP_K", "4"))
        self.coupon_hard_max_inr = 1000

    def resolve_llm(self):
        """Return OpenAI-compatible connection info for a remote provider.

        Returns ``None`` when the local engine should be used: provider is local,
        unknown, or the remote provider is not fully configured (base/key/model).
        This guarantees the app always boots and works offline.
        """
        provider = (self.llm_provider or "local").strip().lower()
        if provider in ("", "local", "offline", "none"):
            return None

        preset = PROVIDER_PRESETS.get(provider)
        if preset is None:
            return None

        base_url = (self.llm_base_url or preset["base_url"]).strip().rstrip("/")
        model = (self.llm_model or preset["model"]).strip()

        api_key = (self.llm_api_key or "").strip()
        if not api_key:
            for env_name in preset["key_envs"]:
                value = os.getenv(env_name, "").strip()
                if value:
                    api_key = value
                    break

        if not (base_url and api_key and model):
            return None

        return {
            "provider": preset["provider"],
            "base_url": base_url,
            "api_key": api_key,
            "model": model,
            "timeout": self.llm_timeout,
        }


settings = Settings()
