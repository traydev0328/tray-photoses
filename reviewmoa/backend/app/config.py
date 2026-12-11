from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./reviewmoa.db"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    naver_client_id: str = ""
    naver_client_secret: str = ""
    allow_demo_source: bool = True
    secret_key: str = "change-me"
    cors_origins: str = "http://localhost:3000"
    token_ttl_hours: int = 24 * 14


settings = Settings()

# 카테고리별 캐시 유효기간(시간). 기획서: 기본 2~3일, 제품은 짧게, 맛집/영화는 길게
CACHE_TTL_HOURS = {
    "product": 24,
    "service": 48,
    "food": 96,
    "movie": 96,
    "other": 72,
}

CATEGORIES = {
    "product": "제품",
    "food": "맛집",
    "movie": "영화",
    "service": "서비스",
    "other": "기타",
}
