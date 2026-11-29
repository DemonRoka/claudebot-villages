"""Where the panel keeps its caches (map tiles, game icons, figures, per-drawing review pages).

Not in the mod's code folder: %APPDATA%\\VintagestoryData\\claudebot-cache\\ (another place — CLAUDEBOT_CACHE).
Layout is the same as before the move: map/, icons/, figures/, architecture/<hash>/.
"""
import os
import shutil
import time
from pathlib import Path

LEGACY = Path(__file__).resolve().parent / "cache"      # where it used to live, inside the code
ARCH_DAYS = 14                                          # review pages of drawings are dropped after this


def cache_root():
    env = os.environ.get("CLAUDEBOT_CACHE")
    if env:
        return Path(env)
    return Path(os.environ.get("APPDATA", os.path.expanduser("~"))) / "VintagestoryData" / "claudebot-cache"


def migrate_legacy():
    """One-time move of the old in-code cache folders to the new place (same layout; nothing is regenerated)."""
    try:
        if not LEGACY.is_dir():
            return
        root = cache_root()
        root.mkdir(parents=True, exist_ok=True)
        for sub in list(LEGACY.iterdir()):
            dst = root / sub.name
            if dst.exists():
                continue                                # already there: leave the old one alone
            shutil.move(str(sub), str(dst))
        if not any(LEGACY.iterdir()):
            LEGACY.rmdir()
    except OSError:
        pass


def purge_old_architecture(days=ARCH_DAYS):
    """Delete review folders architecture/<hash> not touched for `days` days. Returns how many were removed."""
    base = cache_root() / "architecture"
    if not base.is_dir():
        return 0
    limit = time.time() - days * 86400
    gone = 0
    for d in base.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < limit:
                shutil.rmtree(d, ignore_errors=True)
                gone += 1
        except OSError:
            pass
    return gone
