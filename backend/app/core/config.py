from dotenv import load_dotenv
try:
    # pydantic v2 splits BaseSettings into the pydantic-settings package
    from pydantic_settings import BaseSettings
except Exception:
    # fallback for older pydantic versions
    from pydantic import BaseSettings

from typing import List
import os

def load_env():
    if load_dotenv():
        print(" .env loaded successfully")
    else:
        print(".env file not found. Using system environment variables.")

class Settings(BaseSettings):
    GEMINI_API_KEY: str

    REDIS_URL: str

    S3_ENDPOINT_URL: str
    S3_BUCKET_NAME: str
    S3_ACCESS_KEY: str
    S3_SECRET_KEY: str
    # Whether to verify TLS certificates for S3. Can be True/False or a path to a CA bundle file.
    S3_VERIFY: str | bool = True
    # Optional explicit CA bundle path. If set, this will be used for TLS verification.
    S3_CA_BUNDLE: str | None = None

    DATABASE_URL: str

    TEMP_DIR: str
    DEBUG: bool = True

    # Allow CORS origins to be supplied as a JSON array or comma-separated string in env.
    # We'll normalise to a List[str] in `get_settings()`.
    CORS_ORIGINS: str = ""

    FFMPEG_PATH: str = "ffmpeg"

    class Config:
        env_file = ".env"
        extra = "allow"

    def validate(self):
        # Required env checks
        required = [
            "GEMINI_API_KEY",
            "REDIS_URL",
            "S3_ENDPOINT_URL",
            "S3_BUCKET_NAME",
            "S3_ACCESS_KEY",
            "S3_SECRET_KEY",
            "DATABASE_URL",
        ]

        for key in required:
            if getattr(self, key) in (None, "", " "):
                raise ValueError(f"❌ Missing required environment variable: {key}")

        if not os.path.exists(self.TEMP_DIR):
            os.makedirs(self.TEMP_DIR, exist_ok=True)

        if not (self.REDIS_URL.startswith("redis://") or self.REDIS_URL.startswith("rediss://")):
            raise ValueError("❌ REDIS_URL must start with redis:// or rediss://")

        if not self.DATABASE_URL.startswith("postgresql+psycopg2://"):
            raise ValueError(
                "❌ DATABASE_URL must start with postgresql+psycopg2://"
            )

        print("Settings validated successfully")



_settings = None

def get_settings() -> Settings:
    global _settings
    if _settings is None:
        load_env()
        _settings = Settings()
        _settings.validate()

        # Normalise CORS origins: support JSON array or comma-separated string
        try:
            raw = getattr(_settings, "CORS_ORIGINS", "") or ""
            import json

            if isinstance(raw, str):
                raw_str = raw.strip()
                if not raw_str:
                    origins = []
                else:
                    try:
                        parsed = json.loads(raw_str)
                        if isinstance(parsed, list):
                            origins = [str(x) for x in parsed]
                        else:
                            origins = [str(parsed)]
                    except Exception:
                        origins = [s.strip() for s in raw_str.split(",") if s.strip()]
            else:
                origins = list(raw)

            _settings.CORS_ORIGINS = origins
        except Exception:
            _settings.CORS_ORIGINS = []
        print("Settings loaded")
    return _settings
