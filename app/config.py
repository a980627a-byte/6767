from pathlib import Path
import hashlib
import os
import secrets
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    host: str = "0.0.0.0"
    port: int = 8000
    data_dir: Path = BASE_DIR / "data"
    env_path: Path = BASE_DIR / ".env"
    admin_password: str = ""
    site_lock_enabled: bool = False
    site_passcode: str = ""
    session_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "gsat_vocab.db"


settings = Settings()
if os.environ.get("VERCEL") and settings.data_dir == BASE_DIR / "data":
    settings.data_dir = Path("/tmp/data")
settings.data_dir.mkdir(parents=True, exist_ok=True)
settings.uploads_dir.mkdir(parents=True, exist_ok=True)


def get_or_create_session_secret() -> str:
    if settings.session_secret.strip():
        return settings.session_secret.strip()
    if settings.google_client_secret.strip():
        val = hashlib.sha256(f"gsat:{settings.google_client_secret.strip()}".encode("utf-8")).hexdigest()
        settings.session_secret = val
        return val
    secret_file = settings.data_dir / ".session_secret"
    if secret_file.exists():
        val = secret_file.read_text(encoding="utf-8").strip()
        if val:
            settings.session_secret = val
            return val
    val = secrets.token_hex(32)
    secret_file.write_text(val, encoding="utf-8")
    settings.session_secret = val
    return val


def mask_api_key(key: str) -> str:
    clean = key.strip()
    if len(clean) <= 8:
        return "*" * len(clean) if clean else ""
    return f"{clean[:4]}...{clean[-4:]}"


def persist_env_settings(
    *,
    gemini_api_key: str | None = None,
    gemini_model: str | None = None,
    admin_password: str | None = None,
    site_lock_enabled: bool | None = None,
    site_passcode: str | None = None,
) -> None:
    if gemini_api_key is not None:
        settings.gemini_api_key = gemini_api_key.strip()
    if gemini_model is not None and gemini_model.strip():
        settings.gemini_model = gemini_model.strip()
    if admin_password is not None:
        settings.admin_password = admin_password.strip()
    if site_lock_enabled is not None:
        settings.site_lock_enabled = site_lock_enabled
    if site_passcode is not None:
        settings.site_passcode = site_passcode.strip()

    env_lines = [
        f"GEMINI_API_KEY={settings.gemini_api_key}",
        f"GEMINI_MODEL={settings.gemini_model}",
        f"HOST={settings.host}",
        f"PORT={settings.port}",
        f"ADMIN_PASSWORD={settings.admin_password}",
        f"SITE_LOCK_ENABLED={'true' if settings.site_lock_enabled else 'false'}",
        f"SITE_PASSCODE={settings.site_passcode}",
    ]
    settings.env_path.write_text("\n".join(env_lines) + "\n", encoding="utf-8")


def persist_gemini_settings(api_key: str, model: str | None = None) -> None:
    persist_env_settings(gemini_api_key=api_key, gemini_model=model)
