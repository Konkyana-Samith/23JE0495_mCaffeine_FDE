"""Application configuration, read only from environment variables.

No secret has a default value. In production (APP_ENV=production) the app
refuses to start if a required secret is missing, rather than silently falling
back to something insecure.
"""
import os
from dataclasses import dataclass


def _normalise_db_url(url: str) -> str:
    # Hosting providers hand out postgres:// or postgresql:// URLs; we use the
    # psycopg (v3) driver explicitly.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


@dataclass(frozen=True)
class Settings:
    app_env: str
    database_url: str
    session_secret: str
    storage_backend: str  # "supabase" (production) or "memory" (tests only)
    supabase_url: str
    supabase_service_key: str
    supabase_bucket: str
    max_upload_bytes: int = 5 * 1024 * 1024

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


def load_settings() -> Settings:
    app_env = os.environ.get("APP_ENV", "development").strip().lower()
    s = Settings(
        app_env=app_env,
        database_url=_normalise_db_url(os.environ.get("DATABASE_URL", "").strip()),
        session_secret=os.environ.get("SESSION_SECRET", "").strip(),
        storage_backend=os.environ.get("STORAGE_BACKEND", "supabase").strip().lower(),
        supabase_url=os.environ.get("SUPABASE_URL", "").strip().rstrip("/"),
        supabase_service_key=os.environ.get("SUPABASE_SERVICE_KEY", "").strip(),
        supabase_bucket=os.environ.get("SUPABASE_BUCKET", "po-pdfs").strip(),
    )
    problems = []
    if not s.database_url:
        problems.append("DATABASE_URL is not set")
    elif not s.database_url.startswith("postgresql"):
        problems.append("DATABASE_URL must be a PostgreSQL URL")
    if not s.session_secret or len(s.session_secret) < 32:
        problems.append("SESSION_SECRET must be set (at least 32 characters)")
    if s.storage_backend not in ("supabase", "memory"):
        problems.append("STORAGE_BACKEND must be 'supabase' or 'memory'")
    if s.storage_backend == "supabase" and not (s.supabase_url and s.supabase_service_key):
        problems.append("SUPABASE_URL and SUPABASE_SERVICE_KEY must be set")
    if s.is_production and s.storage_backend != "supabase":
        problems.append("Production must use STORAGE_BACKEND=supabase (no local/in-memory files)")
    if problems:
        raise RuntimeError("Invalid configuration: " + "; ".join(problems))
    return s


settings = load_settings()
