"""Runtime configuration. Every value can be overridden with an environment variable."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")


def _normalize_db_url(url: str) -> str:
    """Accept Neon/Render style URLs (postgres:// or postgresql://) and force the psycopg driver."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    def __init__(self) -> None:
        self.DATABASE_URL: str = _normalize_db_url(
            os.getenv("DATABASE_URL", "postgresql+psycopg://twiggy@127.0.0.1:55432/twiggy")
        )
        self.JWT_SECRET: str = os.getenv("JWT_SECRET", "twiggy-dev-secret-change-me-in-production")
        self.JWT_TTL_DAYS: int = int(os.getenv("JWT_TTL_DAYS", "30"))

        # Confirmation window (see README "Decisions" #3).
        self.CONFIRMATION_TTL_SECONDS: int = int(os.getenv("CONFIRMATION_TTL_SECONDS", "600"))
        # Orders whose item total is strictly above this need confirm_high_value=true (README #4).
        self.EXTRA_CONFIRMATION_THRESHOLD: int = int(os.getenv("EXTRA_CONFIRMATION_THRESHOLD", "2000"))

        # Order simulator time multiplier. 1 = real time. 60 = one simulated minute per real second (demos).
        self.SIM_SPEED: float = float(os.getenv("SIM_SPEED", "1"))

        self.AUTO_SEED: bool = _bool("AUTO_SEED", True)
        self.DATA_DIR: Path = Path(os.getenv("TWIGGY_DATA_DIR", str(BACKEND_DIR / "data")))
        origin_raw = os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000,https://*.vercel.app",
        )
        self.CORS_ORIGINS: list[str] = [o.strip() for o in origin_raw.split(",") if o.strip()]


settings = Settings()
