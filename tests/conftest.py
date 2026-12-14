from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.config import Settings

PASSWORD = "panel-test-password-123"


@pytest.fixture
def password_hash() -> str:
    return hashlib.sha256(PASSWORD.encode()).hexdigest()


@pytest.fixture
def apps_dir(tmp_path: Path) -> Path:
    """Finta /srv/apps con due app deployabili e il template da ignorare."""
    for name, tag in [("igautopost", "sha-abc1234"), ("pellewallet", "latest")]:
        d = tmp_path / name
        d.mkdir()
        (d / ".env").write_text(f"IMAGE_TAG={tag}\nPANEL_APP_HOST={name}.example.org\n")
    (tmp_path / "_template").mkdir()
    (tmp_path / "_template" / ".env.example").write_text("IMAGE_TAG=latest\n")
    return tmp_path


@pytest.fixture
def settings(apps_dir: Path, password_hash: str) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test",
        app_host="panel.example.org",
        password_hash=password_hash,
        session_secret="s" * 48,
        apps_dir=str(apps_dir),
        deploy_script=str(apps_dir / "deploy-app.sh"),
    )
