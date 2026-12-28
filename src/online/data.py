from dataclasses import dataclass, field
from datetime import datetime

from src.config import cache_file, read_cache, write_cache
from src.online.fetch import (
    fetch_audio_labels,
    fetch_avatar_roster,
    fetch_event_names,
    fetch_state_candidates,
    fetch_voice_paths,
    fetch_zzz_music,
)
from src.online.sources import source_for

CACHE_KIND = "voice"


@dataclass
class OnlineData:
    game: str
    updated: str = ""
    voice_paths: list = field(default_factory=list)
    names: list = field(default_factory=list)
    # Object id -> [name, category].
    id_names: dict = field(default_factory=dict)
    state_candidates: list = field(default_factory=list)
    # Spelling of an avatar -> the name players see.
    roster: dict = field(default_factory=dict)


def has_online_cache(game):
    return cache_file(CACHE_KIND, game).exists()


def read_online_cache(game):
    document = read_cache(CACHE_KIND, game)
    if document is None or "names" not in document:
        return None
    # Old caches lack the last two until the next Update.
    return OnlineData(
        game=game,
        updated=document.get("updated", ""),
        voice_paths=document.get("voice_paths", []),
        names=document["names"],
        id_names=document.get("id_names", {}),
        state_candidates=document.get("state_candidates", []),
        roster=document.get("avatar_names", {}),
    )


def load_online_data(game, config, force=False, progress=None):
    if not force:
        cached = read_online_cache(game)
        if cached is not None:
            return cached
    source = source_for(game, config)
    data = OnlineData(game)
    data.voice_paths = sorted(fetch_voice_paths(game, source, progress))
    names = set()
    if source.get("music_cfg"):
        music_names, music_titles, data.roster = fetch_zzz_music(source, progress)
        names |= music_names
        data.id_names.update(music_titles)
    if source.get("audio_subtree"):
        audio_names, audio_labels = fetch_audio_labels(source, progress)
        names |= audio_names
        data.id_names.update(audio_labels)
    if source.get("event_files") or source.get("event_subtrees"):
        names |= fetch_event_names(source, progress)
    data.names = sorted(names)
    # A moved table or a missing text map costs the roster only, never the rest of the update.
    if source.get("avatar_textmap"):
        try:
            data.roster = fetch_avatar_roster(source, progress)
        except Exception:
            pass
    data.state_candidates = fetch_state_candidates(source, progress)
    data.updated = datetime.now().strftime("%Y-%m-%d %H:%M")
    write_cache(CACHE_KIND, game, {
        "game": game,
        "updated": data.updated,
        "voice_paths": data.voice_paths,
        "names": data.names,
        "id_names": data.id_names,
        "state_candidates": data.state_candidates,
        "avatar_names": data.roster,
    })
    return data
