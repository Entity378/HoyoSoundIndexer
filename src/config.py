import json
import os
import subprocess
import sys
from pathlib import Path

APP_NAME = "Hoyo Sound Indexer"


def config_dir():
    # Read at call time, so a test run can point LOCALAPPDATA somewhere else.
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "HoyoSoundIndexer"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "HoyoSoundIndexer"


def config_file():
    return config_dir() / "config.json"


def cache_file(kind, game):
    return config_dir() / "cache" / f"{kind}_{game}.json"


def read_cache(kind, game):
    try:
        document = json.loads(cache_file(kind, game).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def write_cache(kind, game, document):
    # Written aside and swapped in, so a crash mid-write never leaves half a cache behind.
    path = cache_file(kind, game)
    partial = path.with_suffix(".tmp")
    text = json.dumps(document, separators=(",", ":"), ensure_ascii=False)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial.write_text(text, encoding="utf-8")
        partial.replace(path)
    except OSError:
        return False
    return True


def load_config():
    try:
        config = json.loads(config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return config if isinstance(config, dict) else {}


def save_config(config):
    path = config_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    except OSError:
        pass


def hidden_window_kwargs():
    if os.name != "nt":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return {"startupinfo": startup}
