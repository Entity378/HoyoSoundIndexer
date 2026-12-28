import argparse
import re
import sys
import time
from collections import Counter
from pathlib import Path

from src.config import APP_NAME, load_config
from src.games import GAME_PROFILES
from src.harvest import default_harvest_prefixes, harvest_folder
from src.names_io import export_json, export_txt, merge_unique, read_names_file
from src.online.data import load_online_data
from src.pipeline import resolve_all_matches
from src.scan import scan_folder
from src.vocabulary import DEFAULT_HARVEST_PREFIXES
from src.voice.from_harvest import HarvestedVoice, import_voice_sources

_LOG_PROGRESS_SECONDS = 5
_PROGRESS_LINE_WIDTH = 90


def build_parser():
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--scan", help="folder to scan (CLI mode)")
    parser.add_argument("--names", help="txt file with names")
    parser.add_argument("--sample", type=int, default=10, help="how many matches to print")
    parser.add_argument("--export-json", help="write matched events (with ids/wems/sources) to this json")
    parser.add_argument("--export-txt", help="write the clean matched event-name list to this txt")
    parser.add_argument("--harvest", help="folder to raw-scan for candidate event names (e.g. the game Blocks folder)")
    parser.add_argument("--harvest-prefixes",
                        help="comma-separated name prefixes "
                             f"(default: those of --harvest-game, else {DEFAULT_HARVEST_PREFIXES})")
    parser.add_argument("--harvest-out", help="also write the raw candidate list to this txt")
    parser.add_argument("--vo-out", help="write harvested voice prefixes/names to this json")
    parser.add_argument("--vo-in", help="reuse voice prefixes/names from this json")
    parser.add_argument("--vo-import", help="folder/file of game-config json to pull voice paths (*.wem) from")
    parser.add_argument("--vo-online", choices=list(GAME_PROFILES),
                        help="download & use online voice-name data (Dimbreath repos) for this game")
    parser.add_argument("--vo-online-refresh", action="store_true",
                        help="force re-download of the online voice data (ignore the local cache)")
    parser.add_argument("--harvest-game", choices=list(GAME_PROFILES),
                        help="decrypt .blk asset bundles for this game (Blocks folder) instead of raw scanning")
    parser.add_argument("--no-crack", action="store_true",
                        help="skip the deep name cracking (use a saved export as --names instead)")
    return parser


def wants_cli(args):
    return bool(args.scan or args.harvest or args.vo_online)


class CliProgress:
    # A phase is a message with its numbers left out, so a growing count does not restart the timer.

    def __init__(self):
        self.phase = None
        self.phase_start = 0.0
        self.last_logged = 0.0

    def __call__(self, done, total, message):
        now = time.time()
        phase = re.sub(r"\d+", "", message)
        if phase != self.phase:
            self.phase = phase
            self.phase_start = now
        percent = done / total * 100 if total else 0
        elapsed = now - self.phase_start
        left = elapsed / done * (total - done) if done else 0
        line = f"{message} {done}/{total} ({percent:.1f}%) {elapsed:.0f}s elapsed, ETA {left:.0f}s"
        if sys.stdout.isatty():
            sys.stdout.write("\r" + line.ljust(_PROGRESS_LINE_WIDTH))
            sys.stdout.flush()
        elif now - self.last_logged >= _LOG_PROGRESS_SECONDS or done >= total:
            self.last_logged = now
            print(line, flush=True)


def run_cli(args):
    progress = CliProgress()
    file_names, online_names, harvested_names = [], [], []
    export = online = harvested_voice = None
    if args.names:
        file_names, export = read_names_file(args.names)
    # The harvested voice data comes from the last option giving any: --vo-import, --vo-in, --harvest.
    if args.vo_import:
        harvested_voice = HarvestedVoice([], import_voice_sources(args.vo_import, progress=progress))
        print(f"  voice paths imported: {len(harvested_voice.sources)}")
    if args.vo_in:
        harvested_voice = HarvestedVoice.load(args.vo_in)
        print(f"  voice data loaded: {len(harvested_voice.prefixes)} prefixes, {len(harvested_voice.sources)} voice names")
    if args.vo_online:
        online = load_online_data(args.vo_online, load_config(), force=args.vo_online_refresh, progress=progress)
        online_names = online.names
        print(f"  online data [{args.vo_online}]: {len(online.voice_paths)} voice, {len(online.names)} names, "
              f"{len(online.id_names)} id-labels, {len(online.state_candidates)} cfg candidates "
              f"(updated {online.updated})")
    if args.harvest:
        started = time.time()
        prefixes = args.harvest_prefixes or default_harvest_prefixes(args.harvest_game)
        harvest = harvest_folder(args.harvest, prefixes, progress=progress, game=args.harvest_game)
        harvested_voice = harvest.voice
        harvested_names = harvest.names
        print()
        print(f"  harvested: {len(harvest.names)} names, {len(harvest.voice.prefixes)} voice prefixes, "
              f"{len(harvest.voice.sources)} voice names in {time.time() - started:.0f}s")
        if args.harvest_out:
            Path(args.harvest_out).write_text("\n".join(harvest.names) + "\n", encoding="utf-8")
            print(f"  candidates written -> {args.harvest_out}")
        if args.vo_out:
            harvest.voice.save(args.vo_out)
            print(f"  voice data written -> {args.vo_out}")
    if not args.scan:
        return

    names = merge_unique(file_names, online_names, harvested_names)
    index = scan_folder(args.scan, progress=progress)
    print()
    for key, value in sorted(index.stats.items()):
        print(f"  {key}: {value}")
    event_ids = index.action_ids_by_event_id
    linked_count = sum(1 for event_id in event_ids if index.wem_ids_of_object(event_id))
    print(f"  events with >=1 resolved wem: {linked_count}/{len(event_ids)}")

    matches, unmatched, counts = resolve_all_matches(index, names, args.scan, export=export, online=online,
                                                     harvested_voice=harvested_voice, progress=progress,
                                                     crack=not args.no_crack)
    if counts.get("local_state_candidates"):
        print(f"\n  local name candidates: {counts['local_state_candidates']} (from the game's own tables)")
    if "voices" in counts:
        external_count = len(index.locations_by_external_id)
        percent = counts["voices"] / max(1, external_count) * 100
        print(f"  voice names recovered: {counts['voices']} / {external_count} externals ({percent:.1f}%)")
    if "labels" in counts:
        print(f"  audio labels applied: {counts['labels']} (MusicSegment & co.)")
    if counts["music_branches"]:
        print(f"  music branches labeled: {counts['music_branches']}")
    if counts["characters"]:
        character_count = len(set(index.character_by_wem_id.values()))
        print(f"  wems tagged with a character: {counts['characters']} ({character_count} characters, from their banks)")
    if not matches and not names:
        return

    kind_counts = Counter(match.kind for match in matches)
    playable_matches = [match for match in matches if match.wem_ids]
    located_count = 0
    for match in playable_matches:
        if any(index.is_located(wem_id) for wem_id in match.wem_ids):
            located_count += 1
    print(f"\n  names: {len(names)}  unmatched: {len(unmatched)}")
    for kind, count in sorted(kind_counts.items()):
        print(f"  {kind} matches: {count}")
    print(f"  matches with wems: {len(playable_matches)} (located: {located_count})")

    if args.export_txt:
        name_count = export_txt(matches, args.export_txt)
        print(f"  exported {name_count} event names -> {args.export_txt}")
    if args.export_json:
        if args.names:
            names_source = args.names
        elif args.harvest:
            names_source = f"harvest:{args.harvest}"
        elif args.vo_online:
            names_source = f"online:{args.vo_online}"
        else:
            names_source = ""
        event_count = export_json(matches, unmatched, index, args.scan, names_source, args.export_json)
        print(f"  exported {event_count} events -> {args.export_json}")
    for match in matches[:args.sample]:
        places = []
        for wem_id in match.wem_ids[:4]:
            locations = index.locations_of(wem_id)
            place = locations[0].label() if locations else "?"
            places.append(f"{wem_id}@{place}")
        print(f"    [{match.kind}] {match.name} -> {len(match.wem_ids)} wem  {places}")
