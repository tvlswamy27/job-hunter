"""Loads config/*.yaml and the environment (secrets)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    profile: dict
    companies: dict
    settings: dict
    data_dir: Path
    env: dict = field(default_factory=dict)

    # Convenience accessors -------------------------------------------------
    def source_enabled(self, name: str) -> bool:
        return bool(self.settings.get("sources", {}).get(name, {}).get("enabled", True))

    def source_opts(self, name: str) -> dict:
        return self.settings.get("sources", {}).get(name, {}) or {}

    def secret(self, name: str) -> str:
        return (self.env.get(name) or "").strip()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jobs.db"

    @property
    def output_dir(self) -> Path:
        p = self.data_dir / "reports"
        p.mkdir(parents=True, exist_ok=True)
        return p


SECRET_NAMES = [
    "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", "EMAIL_TO",
    "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "JOOBLE_KEY", "GEMINI_API_KEY",
]


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader for local runs (GitHub Actions passes real env vars)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load(config_dir: Path | None = None, data_dir: Path | None = None) -> Settings:
    config_dir = Path(config_dir or ROOT / "config")
    _load_dotenv(ROOT / ".env")
    data_dir = Path(data_dir or os.environ.get("JOBHUNTER_DATA_DIR") or ROOT / "data")
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        profile=_read_yaml(config_dir / "profile.yaml"),
        companies=_read_yaml(config_dir / "companies.yaml"),
        settings=_read_yaml(config_dir / "settings.yaml"),
        data_dir=data_dir,
        env={k: os.environ.get(k, "") for k in SECRET_NAMES},
    )
