from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys

FALLBACK_PRODUCTION_API_URL = "https://xeroxy-saas.onrender.com"


@dataclass(frozen=True)
class BuildConfig:
    """Build-time defaults embedded when packaging the Windows agent."""

    default_server_url: str = FALLBACK_PRODUCTION_API_URL


def _candidate_build_config_paths() -> list[Path]:
    paths: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        paths.append(Path(meipass) / "xeroxy_agent" / "build_config.json")
        paths.append(Path(meipass) / "build_config.json")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        paths.append(exe_dir / "build_config.json")
        paths.append(exe_dir / "_internal" / "xeroxy_agent" / "build_config.json")
    paths.append(Path(__file__).resolve().parent / "build_config.json")
    return paths


def load_build_config(config_file: Path | None = None) -> BuildConfig:
    """Load build-time agent defaults from env override or bundled build_config.json."""
    env_url = os.environ.get("XEROXY_AGENT_DEFAULT_SERVER_URL", "").strip().rstrip("/")
    if env_url:
        return BuildConfig(default_server_url=env_url)

    candidates = [config_file] if config_file is not None else _candidate_build_config_paths()
    for path in candidates:
        if path and path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                url = str(raw.get("default_server_url") or "").strip().rstrip("/")
                if url:
                    return BuildConfig(default_server_url=url)
            except Exception:
                continue

    return BuildConfig(default_server_url=FALLBACK_PRODUCTION_API_URL)
