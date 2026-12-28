# Layouts shift across Wwise versions, so most readers probe and validate instead of trusting offsets.
# Each reader takes the HIRC bytes with the offset right after an object's id and the object's end.

import struct
from typing import NamedTuple

from src.model import Kind

HIRC_STATE = 0x01
HIRC_SOUND = 0x02
HIRC_ACTION = 0x03
HIRC_EVENT = 0x04
HIRC_RANSEQ = 0x05
HIRC_SWITCH = 0x06
HIRC_ACTORMIXER = 0x07
HIRC_AUDIO_BUS = 0x08
HIRC_LAYER = 0x09
HIRC_MUSIC_SEGMENT = 0x0A
HIRC_MUSIC_TRACK = 0x0B
HIRC_MUSIC_SWITCH = 0x0C
HIRC_MUSIC_RANSEQ = 0x0D
HIRC_ATTENUATION = 0x0E
HIRC_DIALOGUE_EVENT = 0x0F
HIRC_FX_SHARESET = 0x10
HIRC_FX_CUSTOM = 0x11
HIRC_AUX_BUS = 0x12
HIRC_AUDIO_DEVICE = 0x15

# Objects whose id is the hash of their name, unlike containers and sounds.
KIND_BY_NAMED_OBJECT_TYPE = {
    HIRC_STATE: Kind.STATE,
    HIRC_AUDIO_BUS: "Bus",
    HIRC_AUX_BUS: "Aux bus",
    HIRC_FX_SHARESET: "FX share set",
    HIRC_FX_CUSTOM: "FX",
    HIRC_AUDIO_DEVICE: "Audio device",
    HIRC_ATTENUATION: "Attenuation",
}
CONTAINER_TYPES = {HIRC_RANSEQ, HIRC_SWITCH, HIRC_ACTORMIXER, HIRC_LAYER}
MUSIC_NODE_TYPES = {HIRC_MUSIC_SEGMENT, HIRC_MUSIC_SWITCH, HIRC_MUSIC_RANSEQ}

ACTION_SET_STATE = 18
ACTION_SET_GAME_PARAMETER = 19
ACTION_RESET_GAME_PARAMETER = 20
ACTION_SET_SWITCH = 25
ACTION_TRIGGER = 29
ACTION_TYPE_NAMES = {
    1: "Stop", 2: "Pause", 3: "Resume", 4: "Play", 5: "PlayAndContinue",
    6: "Mute", 7: "Unmute", 8: "SetPitch", 9: "ResetPitch", 10: "SetVolume",
    11: "ResetVolume", 12: "SetBusVolume", 13: "ResetBusVolume",
    14: "SetLowPassFilter", 15: "ResetLowPassFilter", 16: "UseState",
    17: "UnuseState", 18: "SetState", 19: "SetGameParameter",
    20: "ResetGameParameter", 21: "StopEvent", 22: "PauseEvent",
    23: "ResumeEvent", 24: "Duck", 25: "SetSwitch", 26: "SetBypassEffect",
    27: "ResetBypassEffect", 28: "Break", 29: "Trigger", 30: "Seek",
    31: "Release", 32: "SetHighPassFilter", 33: "PlayEvent",
    34: "ResetPlaylist", 48: "ResetHighPassFilter",
}

GROUP_TYPE_SWITCH = 0
SOURCE_PLUGIN_TYPE = 2
# AkBankSourceData is pluginID(4) streamType(1) sourceID(4) mediaSize(4) sourceBits(1).
SOURCE_DATA_SIZE = 14
# AkTrackSrcInfo is trackID(4) sourceID(4) eventID(4) and four doubles.
TRACK_SOURCE_INFO_SIZE = 44
# A tree node is key(4), audio node or child index and count(4), weight(2), probability(2).
TREE_NODE_SIZE = 12
# A SwitchCntr ends with params of one of these sizes.
SWITCH_PARAM_SIZES = (14, 18)
# Counts beyond these limits mean a field is not what the reader assumes.
_MAX_EVENT_ACTIONS = 1000
_MAX_PARENT_FX = 32
_MAX_TRACK_SOURCES = 100
_MAX_TRACK_CLIPS = 500
_MAX_TRACK_AUTOMATIONS = 200
_MAX_AUTOMATION_POINTS = 10000
_MAX_TREE_DEPTH_DIALOGUE = 16
_MAX_TREE_DEPTH_MUSIC = 8
_MAX_SWITCH_ENTRIES = 4096
_MAX_PLUGIN_PARAMS_SIZE = 0x10000
# A candidate music tree needs this share of its leaves pointing at known objects.
_MUSIC_TREE_MIN_VALID_LEAVES = 0.7

# Offset of DirectParentID in NodeBaseParams without FX, and the size of an FX entry, per layout.
PARENT_VARIANTS = {"bus7": (7, 7), "bus6": (6, 7), "flat2": (2, 6)}


class Action(NamedTuple):
    type: int
    target_id: int


class SwitchContainer(NamedTuple):
    group_type: int
    group_id: int
    node_ids_by_value_id: dict


class DecisionTree(NamedTuple):
    # One group per level, and each leaf is (one value id per level, selected node id or 0).
    group_ids: tuple
    group_types: tuple
    leaves: list


def iter_hirc_objects(hirc_bytes):
    # Yields (type, id, offset right after the id, end).
    size = len(hirc_bytes)
    if size < 4:
        return
    object_count = struct.unpack_from("<I", hirc_bytes, 0)[0]
    position = 4
    for _ in range(object_count):
        if position + 9 > size:
            break
        object_type, object_size, object_id = struct.unpack_from("<BII", hirc_bytes, position)
        end = position + 5 + object_size
        if end > size or object_size < 4:
            break
        yield object_type, object_id, position + 9, end
        position = end


def parse_event_actions(hirc_bytes, offset, end):
    # The action count is a varint or a u32 depending on the Wwise version.
    # Whichever one closes exactly on the object end is taken.
    count = 0
    position = offset
    for shift in range(0, 32, 7):
        if position >= end:
            break
        byte = hirc_bytes[position]
        count |= (byte & 0x7F) << shift
        position += 1
        if not byte & 0x80:
            if position + count * 4 == end and count < _MAX_EVENT_ACTIONS:
                return list(struct.unpack_from(f"<{count}I", hirc_bytes, position))
            break
    if offset + 4 <= end:
        count = struct.unpack_from("<I", hirc_bytes, offset)[0]
        if offset + 4 + count * 4 == end and count < _MAX_EVENT_ACTIONS:
            return list(struct.unpack_from(f"<{count}I", hirc_bytes, offset + 4))
    return []


def parse_action(hirc_bytes, offset, end):
    if offset + 6 > end:
        return None
    _, action_type, target_id = struct.unpack_from("<BBI", hirc_bytes, offset)
    return Action(action_type, target_id)


def parse_action_syncs(hirc_bytes, offset, end, action):
    # SetState and SetSwitch end with the group and value ids, after the property and modifier lists.
    if action.type == ACTION_TRIGGER:
        return [(action.target_id, Kind.TRIGGER)]
    if action.type in (ACTION_SET_GAME_PARAMETER, ACTION_RESET_GAME_PARAMETER):
        return [(action.target_id, Kind.GAME_PARAMETER)]
    if action.type not in (ACTION_SET_STATE, ACTION_SET_SWITCH):
        return []
    position = offset + 7
    for entry_size in (5, 9):
        if position >= end:
            return []
        position += 1 + hirc_bytes[position] * entry_size
    if position + 8 > end:
        return []
    group_id, value_id = struct.unpack_from("<II", hirc_bytes, position)
    if action.type == ACTION_SET_STATE:
        return [(group_id, Kind.STATE_GROUP), (value_id, Kind.STATE)]
    return [(group_id, Kind.SWITCH_GROUP), (value_id, Kind.SWITCH)]


def parse_sound(hirc_bytes, offset, end):
    # Returns (wem id, offset of the NodeBaseParams), the offset None when a plugin block hides it.
    if offset + SOURCE_DATA_SIZE > end:
        return None
    plugin_id, _, wem_id = struct.unpack_from("<IBI", hirc_bytes, offset)
    params_offset = offset + SOURCE_DATA_SIZE
    if plugin_id & 0xF == SOURCE_PLUGIN_TYPE:
        if params_offset + 4 > end:
            return wem_id, None
        plugin_params_size = struct.unpack_from("<I", hirc_bytes, params_offset)[0]
        params_offset += 4
        if plugin_params_size < _MAX_PLUGIN_PARAMS_SIZE:
            params_offset += plugin_params_size
    return wem_id, params_offset


def parse_music_track(hirc_bytes, offset, end):
    # Returns (wem ids, offset of the NodeBaseParams), the offset None when the clip automation does not add up.
    if offset + 5 > end:
        return None
    source_count = struct.unpack_from("<I", hirc_bytes, offset + 1)[0]
    position = offset + 5
    if source_count > _MAX_TRACK_SOURCES or position + source_count * SOURCE_DATA_SIZE > end:
        return None
    wem_ids = set()
    for _ in range(source_count):
        wem_ids.add(struct.unpack_from("<I", hirc_bytes, position + 5)[0])
        position += SOURCE_DATA_SIZE
    params_offset = None
    if position + 4 <= end:
        clip_count = struct.unpack_from("<I", hirc_bytes, position)[0]
        position += 4
        if clip_count <= _MAX_TRACK_CLIPS and position + clip_count * TRACK_SOURCE_INFO_SIZE <= end:
            for _ in range(clip_count):
                wem_ids.add(struct.unpack_from("<I", hirc_bytes, position + 4)[0])
                position += TRACK_SOURCE_INFO_SIZE
            params_offset = _track_params_offset(hirc_bytes, position + 4)
    # A zero source is an empty slot, never a wem.
    wem_ids.discard(0)
    return wem_ids, params_offset


def _track_params_offset(hirc_bytes, position):
    try:
        automation_count = struct.unpack_from("<I", hirc_bytes, position)[0]
        position += 4
        if automation_count > _MAX_TRACK_AUTOMATIONS:
            return None
        for _ in range(automation_count):
            point_count = struct.unpack_from("<I", hirc_bytes, position + 8)[0]
            if point_count > _MAX_AUTOMATION_POINTS:
                return None
            position += 12 + 12 * point_count
    except struct.error:
        return None
    return position + 5


def parse_parent(hirc_bytes, offset, end, variant):
    parent_offset, fx_size = PARENT_VARIANTS[variant]
    if offset + 2 > end:
        return None
    fx_count = hirc_bytes[offset + 1]
    position = offset + parent_offset
    if fx_count:
        if fx_count > _MAX_PARENT_FX:
            return None
        position += 1 + fx_count * fx_size
    if position + 4 > end:
        return None
    return struct.unpack_from("<I", hirc_bytes, position)[0]


def calibrate_parent_variant(samples, object_ids):
    best_variant, best_score = "bus7", -1.0
    for variant in PARENT_VARIANTS:
        parent_count = known_count = 0
        for hirc_bytes, offset, end in samples:
            parent_id = parse_parent(hirc_bytes, offset, end, variant)
            if parent_id is None:
                continue
            parent_count += 1
            if parent_id == 0 or parent_id in object_ids:
                known_count += 1
        score = known_count / parent_count if parent_count else 0.0
        if score > best_score:
            best_variant, best_score = variant, score
    return best_variant, best_score


def parse_dialogue_node_ids(hirc_bytes, offset, end):
    # Every node of the tree gives its id, or a child index the caller tells apart by the known object ids.
    if offset + 10 > end:
        return []
    depth = struct.unpack_from("<I", hirc_bytes, offset + 1)[0]
    if depth > _MAX_TREE_DEPTH_DIALOGUE:
        return []
    position = offset + 5 + depth * 5
    if position + 5 > end:
        return []
    tree_size = struct.unpack_from("<I", hirc_bytes, position)[0]
    position += 5
    if tree_size > end - position + 4 or tree_size % TREE_NODE_SIZE:
        return []
    node_ids = []
    for node_offset in range(position, position + tree_size, TREE_NODE_SIZE):
        node_ids.append(struct.unpack_from("<I", hirc_bytes, node_offset + 4)[0])
    return node_ids


def decode_decision_tree(tree_bytes, depth):
    # Children always sit forward in the node array, so a union that cannot point there is an audio node.
    # There is no cap on the child count: a big switch's default branch has hundreds of children.
    nodes = [(key, union) for key, union, _, _ in struct.iter_unpack("<IIHH", tree_bytes)]
    if not nodes:
        return None
    leaves = []

    def visit(node_index, path):
        key, union = nodes[node_index]
        path = path + (key,)
        child_index, child_count = union & 0xFFFF, union >> 16
        if len(path) >= depth or child_count == 0 or child_index <= node_index or child_index + child_count > len(nodes):
            leaves.append((path, union))
            return
        for i in range(child_index, child_index + child_count):
            visit(i, path)

    root_union = nodes[0][1]
    child_index, child_count = root_union & 0xFFFF, root_union >> 16
    if not child_count or child_index + child_count > len(nodes):
        return None
    for i in range(child_index, child_index + child_count):
        visit(i, ())
    return leaves


def parse_dialogue_tree(hirc_bytes, offset, end):
    # A DialogueEvent starts with probability(1), depth(4), one group entry(5) per level, tree size(4), mode(1).
    if offset + 10 > end:
        return None
    depth = struct.unpack_from("<I", hirc_bytes, offset + 1)[0]
    if not depth or depth > _MAX_TREE_DEPTH_DIALOGUE:
        return None
    position = offset + 5
    if position + depth * 5 + 5 > end:
        return None
    group_ids = struct.unpack_from(f"<{depth}I", hirc_bytes, position)
    group_types = tuple(hirc_bytes[position + 4 * depth:position + 5 * depth])
    position += depth * 5
    tree_size = struct.unpack_from("<I", hirc_bytes, position)[0]
    position += 5
    if tree_size % TREE_NODE_SIZE or position + tree_size > end:
        return None
    leaves = decode_decision_tree(hirc_bytes[position:position + tree_size], depth)
    return DecisionTree(group_ids, group_types, leaves) if leaves else None


def parse_music_switch_tree(hirc_bytes, offset, end, object_ids):
    # The tree ends a MusicSwitchCntr whose front shifts across Wwise versions, so it is probed from the end.
    # A candidate must match its depth and point at known objects.
    for tree_size in range(TREE_NODE_SIZE, end - offset - 9, TREE_NODE_SIZE):
        size_offset = end - tree_size - 5
        if size_offset - 9 < offset:
            break
        if struct.unpack_from("<I", hirc_bytes, size_offset)[0] != tree_size:
            continue
        for depth in range(1, _MAX_TREE_DEPTH_MUSIC + 1):
            depth_offset = size_offset - 5 * depth - 4
            if depth_offset < offset:
                break
            if struct.unpack_from("<I", hirc_bytes, depth_offset)[0] != depth:
                continue
            leaves = decode_decision_tree(hirc_bytes[size_offset + 5:end], depth)
            if not leaves:
                continue
            valid_count = sum(1 for _, node_id in leaves if node_id == 0 or node_id in object_ids)
            if valid_count < len(leaves) * _MUSIC_TREE_MIN_VALID_LEAVES:
                continue
            groups_offset = depth_offset + 4
            group_ids = struct.unpack_from(f"<{depth}I", hirc_bytes, groups_offset)
            group_types = tuple(hirc_bytes[groups_offset + 4 * depth:groups_offset + 5 * depth])
            return DecisionTree(group_ids, group_types, leaves)
    return None


def parse_switch_container(hirc_bytes, offset, end, object_ids):
    # The NodeBaseParams size varies, so every offset is probed for a tail that closes on the object end.
    for group_offset in range(offset, end - 22):
        group_type = hirc_bytes[group_offset]
        if group_type > 1 or hirc_bytes[group_offset + 9] > 1:
            continue
        group_id = struct.unpack_from("<I", hirc_bytes, group_offset + 1)[0]
        if not group_id:
            continue
        child_count = struct.unpack_from("<I", hirc_bytes, group_offset + 10)[0]
        position = group_offset + 14
        if child_count > _MAX_SWITCH_ENTRIES or position + child_count * 4 + 4 > end:
            continue
        child_ids = struct.unpack_from(f"<{child_count}I", hirc_bytes, position)
        if any(child_id not in object_ids for child_id in child_ids):
            continue
        assignments = _read_switch_assignments(hirc_bytes, position + child_count * 4, end)
        if assignments is None:
            continue
        node_ids_by_value_id, position = assignments
        param_count = struct.unpack_from("<I", hirc_bytes, position)[0]
        if any(position + 4 + param_count * param_size == end for param_size in SWITCH_PARAM_SIZES):
            return SwitchContainer(group_type, group_id, node_ids_by_value_id)
    return None


def _read_switch_assignments(hirc_bytes, position, end):
    # Some banks assign nodes the child list leaves out.
    value_count = struct.unpack_from("<I", hirc_bytes, position)[0]
    position += 4
    if value_count > _MAX_SWITCH_ENTRIES:
        return None
    node_ids_by_value_id = {}
    for _ in range(value_count):
        if position + 8 > end:
            return None
        value_id, node_count = struct.unpack_from("<II", hirc_bytes, position)
        position += 8
        if node_count > _MAX_SWITCH_ENTRIES or position + node_count * 4 > end:
            return None
        node_ids = struct.unpack_from(f"<{node_count}I", hirc_bytes, position)
        node_ids_by_value_id.setdefault(value_id, set()).update(node_ids)
        position += node_count * 4
    if position + 4 > end:
        return None
    return node_ids_by_value_id, position
