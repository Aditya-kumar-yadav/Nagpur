from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite+aiosqlite:///./partpulse_next.db"
    gemini_api_key: str = ""
    google_routes_api_key: str = ""
    mapbox_access_token: str = ""
    osrm_base_url: str = "https://router.project-osrm.org"
    mineru_api_url: str = ""
    clerk_secret_key: str = ""
    clerk_publishable_key: str = ""
    clerk_frontend_api_url: str = "https://proud-snapper-1772.clerk.accounts.dev"
    clerk_backend_api_url: str = "https://api.clerk.com"
    clerk_jwks_url: str = "https://proud-snapper-1772.clerk.accounts.dev/.well-known/jwks.json"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")


settings = Settings()
