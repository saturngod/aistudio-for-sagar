"""Runtime settings. Override with environment variables prefixed BRIDGE_."""

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
APP_NAME = "AI Studio Bridge"


def is_frozen() -> bool:
    """True inside the packaged desktop app (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def data_dir() -> Path:
    """Where the profile, debug snapshots and config live.

    From source this is the project folder (as before). The packaged app cannot write
    inside its own bundle, so it uses the per-user app data folder instead.
    """
    if is_frozen():
        from platformdirs import user_data_dir

        return Path(user_data_dir(APP_NAME, appauthor=False))
    return PROJECT_DIR

# Camoufox only uses its bundled fonts unless system font families are listed here.
# Without a Myanmar family, Burmese shows as empty boxes. Each family must be installed
# on the machine. Override with BRIDGE_FONTS (comma-separated).
MYANMAR_FONTS_BY_PLATFORM = {
    "darwin": ("Myanmar Sangam MN", "Noto Sans Myanmar"),
    "win32": ("Myanmar Text", "Myanmar Khyay"),
    "linux": ("Noto Sans Myanmar", "Padauk"),
}


# Camoufox OS fingerprint matching this machine. Pinning it keeps the font set stable
# between launches (otherwise Camoufox picks an OS at random).
OS_BY_PLATFORM = {"darwin": "macos", "win32": "windows", "linux": "linux"}


def default_os() -> str:
    return OS_BY_PLATFORM.get(sys.platform, "linux")


def default_fonts() -> tuple[str, ...]:
    return MYANMAR_FONTS_BY_PLATFORM.get(sys.platform, MYANMAR_FONTS_BY_PLATFORM["linux"])


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8787
    # Persistent Camoufox profile: keeps the Google sign-in between runs.
    profile_dir: Path = field(default_factory=lambda: data_dir() / ".browser-profile")
    # Where failure snapshots (screenshot + HTML) are written for selector debugging.
    debug_dir: Path = field(default_factory=lambda: data_dir() / "debug")
    studio_url: str = "https://aistudio.google.com/prompts/new_chat"
    # How long to wait for a manual Google sign-in when the profile is logged out.
    login_timeout_s: float = 600.0
    # Max time for one prompt (paste -> finished answer).
    response_timeout_s: float = 600.0
    # Answer text must stay unchanged this long before it counts as finished.
    stable_seconds: float = 2.5
    fonts: tuple[str, ...] = field(default_factory=lambda: default_fonts())
    browser_os: str = field(default_factory=lambda: default_os())
    # AI Studio "System instructions" text, applied before every prompt. Empty = none.
    system_instruction: str = ""
    # CLI only: keep the Python process out of the macOS Dock. The desktop app is a
    # real app window, so it turns this off.
    hide_dock_icon: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        base = cls()
        return cls(
            host=os.environ.get("BRIDGE_HOST", base.host),
            port=int(os.environ.get("BRIDGE_PORT", base.port)),
            profile_dir=Path(os.environ.get("BRIDGE_PROFILE_DIR", base.profile_dir)),
            debug_dir=Path(os.environ.get("BRIDGE_DEBUG_DIR", base.debug_dir)),
            studio_url=os.environ.get("BRIDGE_STUDIO_URL", base.studio_url),
            login_timeout_s=float(os.environ.get("BRIDGE_LOGIN_TIMEOUT_S", base.login_timeout_s)),
            response_timeout_s=float(os.environ.get("BRIDGE_RESPONSE_TIMEOUT_S", base.response_timeout_s)),
            stable_seconds=float(os.environ.get("BRIDGE_STABLE_SECONDS", base.stable_seconds)),
            fonts=_fonts_from_env(),
            browser_os=os.environ.get("BRIDGE_BROWSER_OS", default_os()),
            system_instruction=_system_instruction_from_file(),
        )


def config_path() -> Path:
    return Path(os.environ.get("BRIDGE_CONFIG", data_dir() / "bridge.config.json"))


def _system_instruction_from_file() -> str:
    """Read `system_instruction` from the JSON config file (missing file = no instruction)."""
    path = config_path()
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path}: {exc}") from exc
    value = data.get("system_instruction", "")
    if not isinstance(value, str):
        raise ValueError(f"'system_instruction' in {path} must be a string.")
    return value.strip()


def _fonts_from_env() -> tuple[str, ...]:
    raw = os.environ.get("BRIDGE_FONTS")
    if raw is None:
        return default_fonts()
    return tuple(f.strip() for f in raw.split(",") if f.strip())
