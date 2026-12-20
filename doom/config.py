"""Load DOOM configuration from config.yaml and secrets from .env."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.yaml"
DEFAULT_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


@dataclass(frozen=True)
class ModelTier:
    """One routing tier in config.yaml (local rules or a Gemini model)."""

    name: str
    kind: str
    enabled: bool = True
    model_id: str | None = None


@dataclass(frozen=True)
class DoomConfig:
    """Typed view over config.yaml plus GEMINI_API_KEY from .env."""

    raw: dict[str, Any]
    api_key: str | None
    app_name: str
    session_idle_timeout_seconds: int
    max_reply_sentences: int
    ptt_hotkey: str
    kill_hotkey: str
    api_version: str
    live_model: str
    tiers: list[ModelTier]
    active_gemini_tier: str
    max_retries_429: int
    backoff_base_seconds: float
    voice_backend: str
    sample_rate: int
    channels: int
    kill_phrase: str
    stt_provider: str
    groq_whisper_model: str
    max_record_seconds: int
    groq_api_key: str | None
    wake_word_enabled: bool
    wake_word_model: str
    wake_word_threshold: float
    allowlist: set[str]
    permissions: dict[str, str]
    apps: dict[str, list[str]]
    persona: str
    allowed_uri_schemes: set[str] = field(default_factory=set)
    ui_config: dict[str, Any] = field(default_factory=dict)
    agent_max_steps: int = 10
    agent_max_gemini_requests: int = 10
    agent_step_timeout_seconds: int = 10
    agent_max_ui_elements: int = 40
    confirm_labels: list[str] = field(default_factory=lambda: ["send", "delete", "remove", "pay", "buy", "purchase", "uninstall", "erase", "format", "transfer"])
    confirm_keys: set[str] = field(default_factory=lambda: {"ctrl+shift+delete", "shift+delete"})
    confirm_close_only_if_unsaved: bool = True
    browser_cdp_url: str = "http://127.0.0.1:9222"
    browser_profile_dir: str = ".doom_chrome_profile"
    browser_chrome_exe: str = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    nvidia_api_key: str | None = None
    silence_seconds: float = 1.5
    max_listen_seconds: float = 15.0
    no_speech_timeout_seconds: float = 5.0
    energy_threshold: float = 0.015
    post_speech_cooldown_seconds: float = 0.6

    def get_active_gemini_model(self) -> str | None:
        """Return the model_id for the active enabled Gemini tier, or None."""
        for tier in self.tiers:
            if tier.name == self.active_gemini_tier and tier.kind == "gemini" and tier.enabled:
                return tier.model_id
        for tier in self.tiers:
            if tier.kind == "gemini" and tier.enabled and tier.model_id:
                return tier.model_id
        return None


def load_config(
    config_path: Path | None = None,
    env_path: Path | None = None,
    override_env: bool = False,
) -> DoomConfig:
    """Load config.yaml and .env into a DoomConfig instance."""
    cfg_path = config_path or DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        raise FileNotFoundError(f"Config file not found: {cfg_path}")

    target_env = env_path or DEFAULT_ENV_PATH
    if target_env.exists():
        load_dotenv(target_env, override=override_env)

    with cfg_path.open("r", encoding="utf-8") as fh:
        raw: dict[str, Any] = yaml.safe_load(fh) or {}

    app_sec = raw.get("app", {})
    hk_sec = raw.get("hotkeys", {})
    models_sec = raw.get("models", {})
    voice_sec = raw.get("voice", {})
    wake_sec = raw.get("wake_word", {})
    agent_sec = raw.get("agent", {})
    browser_sec = raw.get("browser", {})
    confirm_sec = raw.get("confirm_rules", {})

    tiers = [
        ModelTier(
            name=str(t.get("name", "")),
            kind=str(t.get("kind", "")),
            enabled=bool(t.get("enabled", True)),
            model_id=t.get("model_id"),
        )
        for t in models_sec.get("tiers", [])
    ]

    api_key = (os.getenv("GEMINI_API_KEY") or "").strip() or None
    groq_api_key = (os.getenv("GROQ_API_KEY") or "").strip() or None
    nvidia_api_key = (os.getenv("NVIDIA_API_KEY") or "").strip() or None

    raw_apps = raw.get("apps", {})
    apps: dict[str, list[str]] = {}
    for name, value in raw_apps.items():
        key = str(name).strip().lower()
        if isinstance(value, list):
            apps[key] = [str(part) for part in value]
        else:
            apps[key] = [str(value)]

    raw_perms = raw.get("permissions", {})
    permissions = {str(k): str(v).upper() for k, v in raw_perms.items()}

    return DoomConfig(
        raw=raw,
        api_key=api_key,
        app_name=str(app_sec.get("name", "DOOM")),
        session_idle_timeout_seconds=int(app_sec.get("session_idle_timeout_seconds", 30)),
        max_reply_sentences=int(app_sec.get("max_reply_sentences", 2)),
        ptt_hotkey=str(hk_sec.get("push_to_talk", "<ctrl>+<alt>+<space>")),
        kill_hotkey=str(hk_sec.get("kill_switch", "<ctrl>+<alt>+<esc>")),
        api_version=str(models_sec.get("api_version", "v1beta")),
        live_model=str(models_sec.get("live_model", "gemini-3.8-live")),
        tiers=tiers,
        active_gemini_tier=str(models_sec.get("active_gemini_tier", "small")),
        max_retries_429=int(models_sec.get("max_retries_429", 3)),
        backoff_base_seconds=float(models_sec.get("backoff_base_seconds", 1.5)),
        voice_backend=str(voice_sec.get("backend", "hybrid")),
        sample_rate=int(voice_sec.get("sample_rate", 16000)),
        channels=int(voice_sec.get("channels", 1)),
        kill_phrase=str(voice_sec.get("kill_phrase", "doom stop")).lower(),
        stt_provider=str(voice_sec.get("stt_provider", "auto")).lower(),
        groq_whisper_model=str(voice_sec.get("groq_whisper_model", "whisper-large-v3-turbo")),
        max_record_seconds=int(voice_sec.get("max_record_seconds", 15)),
        groq_api_key=groq_api_key,
        nvidia_api_key=nvidia_api_key,
        wake_word_enabled=bool(wake_sec.get("enabled", False)),
        wake_word_model=str(wake_sec.get("model_name", "hey_jarvis")),
        wake_word_threshold=float(wake_sec.get("threshold", 0.5)),
        allowlist={str(item) for item in raw.get("allowlist", [])},
        permissions=permissions,
        apps=apps,
        persona=str(raw.get("persona", "")).strip(),
        allowed_uri_schemes={str(s).strip().lower().rstrip(":") for s in raw.get("allowed_uri_schemes", [])},
        ui_config=dict(raw.get("ui", {})),
        agent_max_steps=int(agent_sec.get("max_steps", 10)),
        agent_max_gemini_requests=int(agent_sec.get("max_gemini_requests_per_command", 10)),
        agent_step_timeout_seconds=int(agent_sec.get("step_timeout_seconds", 10)),
        agent_max_ui_elements=int(agent_sec.get("max_ui_elements", 40)),
        confirm_labels=[str(x).strip().lower() for x in confirm_sec.get("labels", ["send", "delete", "remove", "pay", "buy", "purchase", "uninstall", "erase", "format", "transfer"])],
        confirm_keys={str(x).strip().lower().replace(" ", "") for x in confirm_sec.get("keys", ["ctrl+shift+delete", "shift+delete"])},
        confirm_close_only_if_unsaved=bool(confirm_sec.get("confirm_close_only_if_unsaved", True)),
        browser_cdp_url=str(browser_sec.get("cdp_url", "http://127.0.0.1:9222")),
        browser_profile_dir=str(browser_sec.get("profile_dir", ".doom_chrome_profile")),
        browser_chrome_exe=str(browser_sec.get("chrome_exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe")),
        silence_seconds=float(voice_sec.get("silence_seconds", 1.5)),
        max_listen_seconds=float(voice_sec.get("max_listen_seconds", 15.0)),
        no_speech_timeout_seconds=float(voice_sec.get("no_speech_timeout_seconds", 5.0)),
        energy_threshold=float(voice_sec.get("energy_threshold", 0.015)),
        post_speech_cooldown_seconds=float(voice_sec.get("post_speech_cooldown_seconds", 0.6)),
    )
