"""Configurazione via env (prefisso PANEL_). In prod password e session secret sono obbligatori."""

from __future__ import annotations

import hashlib
import hmac

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PANEL_", env_file=".env", extra="ignore")

    app_env: str = "dev"
    app_host: str = "localhost:8000"
    password_hash: str = ""  # sha256 esadecimale della password di accesso
    session_secret: str = ""
    apps_dir: str = "/srv/apps"
    deploy_script: str = "/srv/platform/bin/deploy-app.sh"
    docker_bin: str = "docker"
    log_tail: int = 300
    session_max_age_s: int = 12 * 3600

    def __init__(self, **kw: object) -> None:
        super().__init__(**kw)  # type: ignore[arg-type]
        if self.is_prod and (not self.password_hash or not self.session_secret):
            raise ValueError("In prod servono PANEL_PASSWORD_HASH e PANEL_SESSION_SECRET")

    @property
    def is_prod(self) -> bool:
        return self.app_env == "prod"

    def check_password(self, password: str) -> bool:
        digest = hashlib.sha256(password.encode()).hexdigest()
        return hmac.compare_digest(digest, self.password_hash)
