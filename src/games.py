import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GameProfile:
    label: str
    blk_format: str
    blocks_folder: tuple
    folder_keywords: tuple


GAME_PROFILES = {
    "ZZZ": GameProfile(
        label="Zenless",
        blk_format="mhy0/mhy1",
        blocks_folder=("ZenlessZoneZero_Data", "StreamingAssets", "Blocks"),
        folder_keywords=("zenlesszonezero", "zenless", "zzz"),
    ),
    "GI": GameProfile(
        label="Genshin",
        blk_format="Blb3",
        blocks_folder=("GenshinImpact_Data", "StreamingAssets", "AssetBundles", "blocks"),
        folder_keywords=("genshin", "yuanshen"),
    ),
    "SR": GameProfile(
        label="Star Rail",
        blk_format="mr0k",
        blocks_folder=("StarRail_Data", "StreamingAssets", "Asb", "Windows"),
        folder_keywords=("starrail", "star rail", "hkrpg", "honkai"),
    ),
}
DEFAULT_GAME = "ZZZ"
# ZZZ keeps its config tables in a few data blocks whose strings name the music states.
ZZZ_DATA_BLOCK_FOLDERS = (
    ("ZenlessZoneZero_Data", "Persistent", "Blocks", "Data"),
    ("Persistent", "Blocks", "Data"),
)
# HSR keeps its config tables and its Lua in the clear, with the names of the events and states they use.
HSR_DATA_FOLDER = "StarRail_Data"
HSR_PLAIN_FOLDERS = (
    ("Persistent", "DesignData"),
    ("Persistent", "Lua"),
    ("StreamingAssets", "DesignData"),
    ("StreamingAssets", "Lua"),
)
_LAUNCHER_GAME_FOLDERS = (("HoYoPlay", "games"), ("miHoYo Launcher", "games"))
_SIBLING_SEARCH_DEPTH = 5


def detect_game_from_path(text):
    text = (text or "").lower()
    for game, profile in GAME_PROFILES.items():
        if any(keyword in text for keyword in profile.folder_keywords):
            return game
    return None


def locate_game_folder(game, near=""):
    # The games sit side by side under one launcher, so the parents of a known folder come first.
    folders = list(Path(near or ".").parents)[:_SIBLING_SEARCH_DEPTH]
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            folders += [Path(base).joinpath(*parts) for parts in _LAUNCHER_GAME_FOLDERS]
    keywords = GAME_PROFILES[game].folder_keywords
    for folder in folders:
        try:
            children = list(folder.iterdir())
        except OSError:
            continue
        for child in children:
            if any(keyword in child.name.lower() for keyword in keywords) and child.is_dir():
                return str(child)
    return ""


def blocks_folder(install_root, game):
    folder = Path(install_root).joinpath(*GAME_PROFILES[game].blocks_folder)
    return folder if folder.is_dir() else None


def persistent_twins(root):
    # Downloaded and hotfix content lands in the Persistent twin of a StreamingAssets folder.
    parts = list(Path(root).parts)
    lowercase_parts = [part.lower() for part in parts]
    if "streamingassets" not in lowercase_parts:
        return []
    parts[lowercase_parts.index("streamingassets")] = "Persistent"
    twin = Path(*parts)
    return [twin] if twin.is_dir() else []


def dedupe_pck_files(paths):
    # A pck found in both roots is read from Persistent, where the launcher writes the patched copy.
    # HSR 4.6 keeps 167 such pairs, whose StreamingAssets copies date from the install and miss the new voices.
    copies_by_key = {}
    for path in paths:
        parts = [part.lower() for part in path.parts]
        asset_root, key = None, str(path).lower()
        for folder in ("streamingassets", "persistent"):
            if folder in parts:
                asset_root, key = folder, "/".join(parts[parts.index(folder) + 1:])
                break
        copies_by_key.setdefault(key, []).append((asset_root, path))
    kept = []
    for copies in copies_by_key.values():
        patched = [path for asset_root, path in copies if asset_root == "persistent"]
        paths_by_preference = patched + [path for _, path in copies]
        kept.append(paths_by_preference[0])
    return sorted(kept), len(paths) - len(kept)
