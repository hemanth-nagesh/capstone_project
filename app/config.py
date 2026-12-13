import os


def _bool(value: str, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() not in ("0", "false", "no", "off")


class Settings:
    def __init__(self) -> None:
        self.api_token = os.getenv("TRUSTDESK_API_TOKEN", "demo-token")
        self.db_path = os.getenv("TRUSTDESK_DB_PATH", "./trustdesk.db")
        self.require_auth = _bool(os.getenv("TRUSTDESK_REQUIRE_AUTH", "true"), True)

        self.llm_provider = os.getenv("TRUSTDESK_LLM_PROVIDER", "local").strip().lower()
        self.llm_base_url = os.getenv("TRUSTDESK_LLM_BASE_URL", "").strip()
        self.llm_api_key = os.getenv("TRUSTDESK_LLM_API_KEY", "").strip()
        self.llm_model = os.getenv("TRUSTDESK_LLM_MODEL", "").strip()
        self.prompt_version = os.getenv("TRUSTDESK_PROMPT_VERSION", "local-rules-v1")

        self.retrieval_top_k = int(os.getenv("TRUSTDESK_RETRIEVAL_TOP_K", "4"))
        self.coupon_hard_max_inr = 1000


settings = Settings()
