from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    gemini_api_key: str = ""
    groq_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    embed_model: str = "gemini-embedding-001"
    database_url: str = "postgresql://tomato:tomato@localhost:5432/tomato"
    redis_url: str = "redis://localhost:6379/0"
    eval_mode: bool = False
    admin_token: str = ""
    all_in_one: bool = False  # one process serves gateway, admin and workers (free hosting)
    gateway_url: str = "http://127.0.0.1:8000"
    agent_api_key: str = ""
    eval_delay: float = 2.0
    usd_inr: float = 90.0
    upstream_timeout: float = 15.0  # seconds before moving to the next provider


settings = Settings()
