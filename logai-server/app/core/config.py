from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str
    supabase_jwt_secret: str | None = None
    supabase_jwt_issuer_check: bool = True
    openai_api_key: str
    gemini_api_key: str | None = None
    port: int = 8080
    # Swagger (/docs) is for the engineering team only: off unless ENABLE_DOCS=true.
    enable_docs: bool = False

    # Browser origins allowed by CORS (comma-separated). Native apps send no Origin.
    cors_origins: str = "http://localhost:3000,http://localhost:8081,http://localhost:19006"

    # Episode pipeline
    episode_idle_minutes: int = 7
    # Hard cap on an open episode's duration: food that never leaves the
    # frame (a bottle on the desk) must not keep an episode open forever.
    episode_max_minutes: int = 75
    episode_max_frames: int = 7
    episode_min_frames: int = 4
    # Live meal: while an episode is open, a provisional meal (state=active)
    # is written from the frames so far, so the dashboard shows food within
    # seconds instead of after the episode closes. Re-analyzed on frame 1, 3,
    # 6, 12, 24, ... (see episodes.should_refresh_live); finalize replaces it.
    live_meal_enabled: bool = True
    live_meal_max_frames: int = 3
    # Comma-separated, first entry is the primary provider whose result
    # becomes the episode's primary_analysis_id; the rest run as shadows.
    analysis_providers: str = "openai,gemini"
    openai_episode_model: str = "gpt-4o"
    gemini_episode_model: str = "gemini-2.5-pro"
    # Per-provider HTTP timeout for one episode analysis call, in seconds.
    analysis_timeout_seconds: int = 120
    # Shared secret the close-stale cron presents in X-Cron-Secret.
    cron_secret: str | None = None

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def analysis_providers_list(self) -> list[str]:
        seen: list[str] = []
        for raw in self.analysis_providers.split(","):
            name = raw.strip().lower()
            if name and name not in seen:
                seen.append(name)
        return seen

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
