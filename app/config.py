from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    groq_api_key: str = ""
    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_strong_model: str = "openai/gpt-oss-120b"

    database_url: str = "postgresql://veridesk:veridesk@localhost:5432/veridesk"

    pricing_mcp_url: str = "http://localhost:8001/mcp"
    crm_mcp_url: str = "http://localhost:8002/mcp"
    ticketing_mcp_url: str = "http://localhost:8003/mcp"

    api_base_url: str = "http://localhost:8000"
    rag_confidence_threshold: float = 0.20
    fastembed_cache_path: str = ".cache/fastembed"

    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_DIM: int = 384

    redis_url: str = "redis://localhost:6379/0"

settings = Settings()