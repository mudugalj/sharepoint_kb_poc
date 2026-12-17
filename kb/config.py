"""Settings, taxonomy and model config. Secrets come only from the environment / .env."""
from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _load(name: str) -> dict:
    return yaml.safe_load((ROOT / "config" / name).read_text(encoding="utf-8"))


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


# Profiles: KB_PROFILE=org loads config/settings.org.yaml on top of settings.yaml (only the keys it sets).
PROFILE = os.environ.get("KB_PROFILE", "").strip()
SETTINGS = _load("settings.yaml")
if PROFILE:
    SETTINGS = _merge(SETTINGS, _load(f"settings.{PROFILE}.yaml"))


def remote_mode() -> str:
    return str((SETTINGS.get("remote") or {}).get("mode", "none")).lower()
TAXONOMY = _load("taxonomy.yaml")
MODELS = _load("models.yaml")

DOMAINS: list[str] = list(TAXONOMY["domains"].keys())
DOC_TYPES: list[str] = list(TAXONOMY["doc_types"])
ORIGINS: list[str] = list(TAXONOMY["origins"].keys())
PROJECTS: dict = TAXONOMY.get("projects", {})


def resolve(p: str | Path) -> Path:
    p = Path(os.path.expanduser(str(p)))
    return p if p.is_absolute() else ROOT / p


def source_root() -> Path:
    return resolve(SETTINGS["source"]["root"])


def db_path() -> Path:
    path = resolve(SETTINGS["db_path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def has_api_key() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def llm_enabled() -> bool:
    mode = str(SETTINGS["tagging"].get("use_llm", "auto")).lower()
    if mode in ("false", "no", "off"):
        return False
    if mode in ("true", "yes", "on"):
        return True
    return has_api_key()
