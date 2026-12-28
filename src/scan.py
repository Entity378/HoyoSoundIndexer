from pathlib import Path

from src.games import dedupe_pck_files, persistent_twins
from src.index import ScanIndex
from src.model import Kind, WemLocation
from src.wwise.bnk import BNKInfo, read_bnk_chunks
from src.wwise.hirc import (
    CONTAINER_TYPES,
    GROUP_TYPE_SWITCH,
    HIRC_ACTION,
    HIRC_DIALOGUE_EVENT,
    HIRC_EVENT,
    HIRC_MUSIC_SWITCH,
    HIRC_MUSIC_TRACK,
    HIRC_SOUND,
    HIRC_SWITCH,
    KIND_BY_NAMED_OBJECT_TYPE,
    MUSIC_NODE_TYPES,
    calibrate_parent_variant,
    iter_hirc_objects,
    parse_action,
    parse_action_syncs,
    parse_dialogue_node_ids,
    parse_dialogue_tree,
    parse_event_actions,
    parse_music_switch_tree,
    parse_music_track,
    parse_parent,
    parse_sound,
    parse_switch_container,
)
from src.wwise.pck import parse_pck

_CALIBRATION_SAMPLES = 4000
_PROGRESS_EVERY_BNKS = 20
# Tracks mostly use the flat layout, and a parent that lands nowhere is retried with the others.
_MUSIC_TRACK_VARIANTS = ("flat2", "bus7", "bus6")


def scan_folder(root, progress=None, cancel=None):
    root = Path(root)
    index = ScanIndex()
    folders = [root] + persistent_twins(root)
    if len(folders) > 1:
        index.stats["persistent_root"] = str(folders[1])
    pck_paths, bnk_paths = set(), set()
    for folder in folders:
        pck_paths.update(folder.rglob("*.pck"))
        bnk_paths.update(folder.rglob("*.bnk"))
    pck_paths, shadowed_count = dedupe_pck_files(sorted(pck_paths))
    if shadowed_count:
        index.stats["shadowed_pck"] = shadowed_count

    file_count = len(pck_paths) + len(bnk_paths)
    if progress:
        progress(0, file_count, "Indexing files...")
    bnks = []
    done = 0
    for pck_path in pck_paths:
        if cancel and cancel():
            return index
        done += 1
        try:
            tables = parse_pck(pck_path)
        except Exception:
            continue
        file_path = str(pck_path)
        for entries, locations_by_id in (
            (tables.sounds, index.locations_by_wem_id),
            (tables.externals, index.locations_by_external_id),
        ):
            for entry in entries:
                language = tables.language(entry.lang_id)
                location = WemLocation(file_path, 0, language, entry.offset, entry.size, "pck")
                locations_by_id[entry.file_id].append(location)
        with open(pck_path, "rb") as f:
            for entry in tables.bnks:
                # The table alone gives the id, so a bank that does not read is still matched by name.
                index.bnk_ids.add(entry.file_id)
                bnk = BNKInfo(file_path, tables.language(entry.lang_id), entry.file_id)
                try:
                    read_bnk_chunks(f, entry.offset, entry.size, bnk)
                except Exception:
                    continue
                _add_bnk(index, bnks, bnk)
        if progress:
            progress(done, file_count, pck_path.name)
    for bnk_path in sorted(bnk_paths):
        if cancel and cancel():
            return index
        done += 1
        bnk = BNKInfo(str(bnk_path), "sfx")
        try:
            with open(bnk_path, "rb") as f:
                read_bnk_chunks(f, 0, bnk_path.stat().st_size, bnk)
        except OSError:
            continue
        # A standalone bank only has the id in its own header.
        bnk.bnk_id = bnk.header_bnk_id
        index.bnk_ids.add(bnk.bnk_id)
        _add_bnk(index, bnks, bnk)
        if progress:
            progress(done, file_count, bnk_path.name)

    # The first pass collects the object ids to calibrate the layout, the second extracts the objects.
    hirc_bnks = [bnk for bnk in bnks if bnk.hirc_size]
    loaded_bnks = []
    container_samples, music_samples = [], []
    if progress:
        progress(0, len(hirc_bnks) or 1, "Parsing HIRC (1/2)...")
    for i, bnk in enumerate(hirc_bnks):
        if cancel and cancel():
            return index
        try:
            with open(bnk.file_path, "rb") as f:
                f.seek(bnk.hirc_offset)
                hirc_bytes = f.read(bnk.hirc_size)
        except OSError:
            continue
        loaded_bnks.append((bnk, hirc_bytes))
        for object_type, object_id, offset, end in iter_hirc_objects(hirc_bytes):
            index.object_ids.add(object_id)
            index.bnk_ids.add(bnk.header_bnk_id)
            if object_type in CONTAINER_TYPES and len(container_samples) < _CALIBRATION_SAMPLES:
                container_samples.append((hirc_bytes, offset, end))
            elif object_type in MUSIC_NODE_TYPES and len(music_samples) < _CALIBRATION_SAMPLES:
                # Music nodes start with a flags byte before their NodeBaseParams.
                music_samples.append((hirc_bytes, offset + 1, end))
        if progress and i % _PROGRESS_EVERY_BNKS == 0:
            progress(i + 1, len(hirc_bnks), "Parsing HIRC (1/2)...")

    container_variant, container_score = calibrate_parent_variant(container_samples, index.object_ids)
    music_variant, music_score = calibrate_parent_variant(music_samples, index.object_ids)
    index.stats["cont_variant"] = f"{container_variant} ({container_score:.0%})"
    index.stats["music_variant"] = f"{music_variant} ({music_score:.0%})"
    if progress:
        progress(0, len(loaded_bnks) or 1, "Parsing HIRC (2/2)...")
    for i, (bnk, hirc_bytes) in enumerate(loaded_bnks):
        if cancel and cancel():
            return index
        _read_objects(index, bnk, hirc_bytes, container_variant, music_variant)
        if progress and i % _PROGRESS_EVERY_BNKS == 0:
            progress(i + 1, len(loaded_bnks), "Parsing HIRC (2/2)...")

    # Every selector's group and value ids become matchable syncs, so state names attach to them.
    for trees_by_id in (index.music_trees_by_id, index.dialogue_trees_by_id):
        for tree in trees_by_id.values():
            for group_id, group_type in zip(tree.group_ids, tree.group_types):
                index.add_sync(group_id, _group_kind(group_type))
            for value_ids, _ in tree.leaves:
                for value_id, group_type in zip(value_ids, tree.group_types):
                    index.add_sync(value_id, _value_kind(group_type))
    for container in index.switch_containers_by_id.values():
        index.add_sync(container.group_id, _group_kind(container.group_type))
        for value_id in container.node_ids_by_value_id:
            index.add_sync(value_id, _value_kind(container.group_type))

    index.stats["pck"] = len(pck_paths)
    index.stats["bnk_inline"] = len(bnks)
    index.stats["music_switch_trees"] = len(index.music_trees_by_id)
    index.stats["dialogue_trees"] = len(index.dialogue_trees_by_id)
    index.stats["switch_containers"] = len(index.switch_containers_by_id)
    index.stats["wem_ids"] = len(index.locations_by_wem_id)
    index.stats["externals"] = len(index.locations_by_external_id)
    index.stats["objects"] = len(index.object_ids)
    index.stats["game_syncs"] = len(index.kind_by_sync_id)
    index.stats["named_objects"] = len(index.kind_by_named_object_id)
    if progress:
        progress(1, 1, "Building reverse index...")
    index.link_nodes()
    index.link_syncs()
    return index


def _add_bnk(index, bnks, bnk):
    bnks.append(bnk)
    for wem_id, offset, size in bnk.embedded_wems:
        location = WemLocation(bnk.file_path, bnk.bnk_id, bnk.language, offset, size, "bnk")
        index.locations_by_wem_id[wem_id].append(location)


def _group_kind(group_type):
    return Kind.SWITCH_GROUP if group_type == GROUP_TYPE_SWITCH else Kind.STATE_GROUP


def _value_kind(group_type):
    return Kind.SWITCH if group_type == GROUP_TYPE_SWITCH else Kind.STATE


def _read_objects(index, bnk, hirc_bytes, container_variant, music_variant):
    for object_type, object_id, offset, end in iter_hirc_objects(hirc_bytes):
        kind = KIND_BY_NAMED_OBJECT_TYPE.get(object_type)
        if kind and object_id not in index.kind_by_named_object_id:
            index.kind_by_named_object_id[object_id] = kind
        try:
            if object_type == HIRC_EVENT:
                # An event may hold no action at all, and a copy that has some wins over one that has none.
                if not index.action_ids_by_event_id.get(object_id):
                    index.action_ids_by_event_id[object_id] = parse_event_actions(hirc_bytes, offset, end)
                if bnk.header_bnk_id:
                    index.bnk_ids_by_event_id[object_id].add(bnk.header_bnk_id)
                index.stats["events"] += 1

            elif object_type == HIRC_ACTION:
                action = parse_action(hirc_bytes, offset, end)
                if action is None:
                    continue
                if object_id not in index.actions_by_id:
                    index.actions_by_id[object_id] = action
                sync_ids = []
                for sync_id, sync_kind in parse_action_syncs(hirc_bytes, offset, end, action):
                    if sync_id:
                        index.add_sync(sync_id, sync_kind)
                        sync_ids.append(sync_id)
                if sync_ids and object_id not in index.sync_ids_by_action_id:
                    index.sync_ids_by_action_id[object_id] = sync_ids

            elif object_type == HIRC_SOUND:
                sound = parse_sound(hirc_bytes, offset, end)
                if sound is None:
                    continue
                wem_id, params_offset = sound
                if wem_id:
                    index.wem_ids_by_node_id[object_id].add(wem_id)
                if params_offset is not None:
                    index.add_parent(object_id, parse_parent(hirc_bytes, params_offset, end, container_variant))

            elif object_type == HIRC_MUSIC_TRACK:
                track = parse_music_track(hirc_bytes, offset, end)
                if track is None:
                    continue
                wem_ids, params_offset = track
                if wem_ids:
                    index.wem_ids_by_node_id[object_id] |= wem_ids
                if params_offset is None:
                    continue
                for variant in _MUSIC_TRACK_VARIANTS:
                    parent_id = parse_parent(hirc_bytes, params_offset, end, variant)
                    if parent_id in index.object_ids:
                        index.add_parent(object_id, parent_id)
                        break

            elif object_type in CONTAINER_TYPES:
                if bnk.header_bnk_id:
                    index.bnk_ids_by_container_id[object_id].add(bnk.header_bnk_id)
                index.add_parent(object_id, parse_parent(hirc_bytes, offset, end, container_variant))
                if object_type != HIRC_SWITCH:
                    continue
                container = parse_switch_container(hirc_bytes, offset, end, index.object_ids)
                known = index.switch_containers_by_id.get(object_id)
                # The same container recurs across banks, and the copy with most assignments wins.
                if container and (known is None or len(container.node_ids_by_value_id) > len(known.node_ids_by_value_id)):
                    index.switch_containers_by_id[object_id] = container

            elif object_type in MUSIC_NODE_TYPES:
                index.add_parent(object_id, parse_parent(hirc_bytes, offset + 1, end, music_variant))
                if object_type != HIRC_MUSIC_SWITCH:
                    continue
                tree = parse_music_switch_tree(hirc_bytes, offset, end, index.object_ids)
                known = index.music_trees_by_id.get(object_id)
                # The same switch recurs across banks, and the fullest copy (Patch.pck) wins.
                if tree and (known is None or len(tree.leaves) > len(known.leaves)):
                    index.music_trees_by_id[object_id] = tree

            elif object_type == HIRC_DIALOGUE_EVENT:
                for node_id in parse_dialogue_node_ids(hirc_bytes, offset, end):
                    if node_id and node_id in index.object_ids:
                        index.node_ids_by_dialogue_event_id[object_id].add(node_id)
                tree = parse_dialogue_tree(hirc_bytes, offset, end)
                known = index.dialogue_trees_by_id.get(object_id)
                if tree and (known is None or len(tree.leaves) > len(known.leaves)):
                    index.dialogue_trees_by_id[object_id] = tree
                if bnk.header_bnk_id:
                    index.bnk_ids_by_event_id[object_id].add(bnk.header_bnk_id)
                index.stats["dialogue_events"] += 1
        except Exception:
            # A malformed object costs only itself.
            index.stats["parse_errors"] += 1
