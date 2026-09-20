from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str
    supabase_jwt_secret: str | None = None
    supabase_jwt_issuer_check: bool = True
    openai_api_key: str
    port: int = 8080

    # Episode pipeline
    episode_idle_minutes: int = 7
    episode_max_frames: int = 7
    episode_min_frames: int = 2

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
