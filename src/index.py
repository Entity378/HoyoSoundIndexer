from collections import defaultdict

from src.wwise.hirc import ACTION_SET_STATE, ACTION_SET_SWITCH

_MAX_PARENT_CHAIN = 64


class ScanIndex:
    def __init__(self):
        self.locations_by_wem_id = defaultdict(list)
        self.locations_by_external_id = defaultdict(list)
        self.bnk_ids = set()

        self.object_ids = set()
        self.action_ids_by_event_id = {}
        self.bnk_ids_by_event_id = defaultdict(set)
        self.actions_by_id = {}
        self.sync_ids_by_action_id = {}
        self.node_ids_by_dialogue_event_id = defaultdict(set)
        self.wem_ids_by_node_id = defaultdict(set)
        self.parent_ids_by_node_id = defaultdict(set)
        # Containers only: a per-character subtree hangs off one, and its bank names the character.
        self.bnk_ids_by_container_id = defaultdict(set)

        # States, switches, their groups, triggers and game parameters.
        self.kind_by_sync_id = {}
        self.kind_by_named_object_id = {}
        self.switch_containers_by_id = {}
        self.music_trees_by_id = {}
        self.dialogue_trees_by_id = {}

        self.wem_ids_under_node_id = {}
        self.wem_ids_by_sync_id = {}
        # The tags of a wem are the (group id, value id) pairs of the selectors above it.
        # Those of an event are the pairs its actions set, with value 0 for a trigger or a game parameter.
        self.tags_by_wem_id = {}
        self.tags_by_event_id = {}
        self.value_ids_by_group_id = {}

        self.character_by_wem_id = {}
        self.shown_name_by_spelling = {}
        # Voice paths say sunna where the events say summer, and Xianyun's NPC lines say liuyun.
        self.avatar_by_codename = {}
        self.avatar_by_voice_name = {}
        self.avatar_by_file_speaker = {}

        self.duration_ms_by_wem_id = {}
        self.stats = defaultdict(int)

    def add_parent(self, node_id, parent_id):
        if parent_id and parent_id in self.object_ids:
            self.parent_ids_by_node_id[node_id].add(parent_id)

    def add_sync(self, sync_id, kind):
        if sync_id and sync_id not in self.kind_by_sync_id:
            self.kind_by_sync_id[sync_id] = kind

    def link_nodes(self):
        # Credits a sound's wems to every node of its first-parent chain and to the other parents of those.
        # Two parents are rare, and one extra level reaches both subtrees.
        wem_ids_under_node_id = defaultdict(set)
        for node_id, wem_ids in self.wem_ids_by_node_id.items():
            chain = {node_id}
            current_id = node_id
            for _ in range(_MAX_PARENT_CHAIN):
                parent_ids = self.parent_ids_by_node_id.get(current_id)
                if not parent_ids:
                    break
                current_id = next(iter(parent_ids))
                if current_id in chain:
                    break
                chain.add(current_id)
            credited_ids = set(chain)
            for member_id in chain:
                credited_ids.update(self.parent_ids_by_node_id.get(member_id, ()))
            for credited_id in credited_ids:
                wem_ids_under_node_id[credited_id] |= wem_ids
        self.wem_ids_under_node_id = dict(wem_ids_under_node_id)

    def event_ids(self):
        return set(self.action_ids_by_event_id) | set(self.node_ids_by_dialogue_event_id)

    def target_ids_of_event(self, event_id):
        target_ids = set()
        for action_id in self.action_ids_by_event_id.get(event_id, ()):
            action = self.actions_by_id.get(action_id)
            if action and action.target_id:
                target_ids.add(action.target_id)
        return target_ids

    def wem_ids_of_object(self, object_id):
        # A node elsewhere may have the same id by chance, and its wems are not the event's.
        node_ids = {object_id}
        if object_id in self.action_ids_by_event_id or object_id in self.node_ids_by_dialogue_event_id:
            node_ids = self.target_ids_of_event(object_id)
            node_ids.update(self.node_ids_by_dialogue_event_id.get(object_id, ()))
        wem_ids = set()
        for node_id in node_ids:
            wem_ids.update(self.wem_ids_under_node_id.get(node_id, ()))
        return sorted(wem_ids)

    def is_located(self, wem_id):
        return wem_id in self.locations_by_wem_id or wem_id in self.locations_by_external_id

    def locations_of(self, wem_id):
        # Biggest first: a bank often holds only the 0.1 s prefetch stub of a streamed wem.
        locations = self.locations_by_wem_id.get(wem_id, []) + self.locations_by_external_id.get(wem_id, [])
        return sorted(locations, key=lambda location: location.size, reverse=True)

    def biggest_location_by_wem_id(self):
        biggest = {}
        for locations_by_id in (self.locations_by_wem_id, self.locations_by_external_id):
            for wem_id, locations in locations_by_id.items():
                for location in locations:
                    known = biggest.get(wem_id)
                    if known is None or location.size > known.size:
                        biggest[wem_id] = location
        return biggest

    def link_syncs(self):
        # A SetState or SetSwitch action tags its event instead, since the event holds no audio.
        wem_ids_by_sync_id = defaultdict(set)
        tags_by_wem_id = defaultdict(set)
        value_ids_by_group_id = defaultdict(set)

        def link(group_id, value_id, wem_ids):
            if not group_id:
                return
            if value_id:
                value_ids_by_group_id[group_id].add(value_id)
            if not wem_ids:
                return
            wem_ids_by_sync_id[group_id] |= wem_ids
            if value_id:
                wem_ids_by_sync_id[value_id] |= wem_ids
                for wem_id in wem_ids:
                    tags_by_wem_id[wem_id].add((group_id, value_id))

        for container in self.switch_containers_by_id.values():
            for value_id, node_ids in container.node_ids_by_value_id.items():
                wem_ids = set()
                for node_id in node_ids:
                    wem_ids.update(self.wem_ids_under_node_id.get(node_id, ()))
                link(container.group_id, value_id, wem_ids)
        for trees_by_id in (self.music_trees_by_id, self.dialogue_trees_by_id):
            for tree in trees_by_id.values():
                for value_ids, node_id in tree.leaves:
                    wem_ids = self.wem_ids_under_node_id.get(node_id, set())
                    for group_id, value_id in zip(tree.group_ids, value_ids):
                        link(group_id, value_id, wem_ids)

        tags_by_event_id = defaultdict(set)
        for event_id, action_ids in self.action_ids_by_event_id.items():
            for action_id in action_ids:
                sync_ids = self.sync_ids_by_action_id.get(action_id)
                if not sync_ids:
                    continue
                action_type = self.actions_by_id[action_id].type
                if action_type in (ACTION_SET_STATE, ACTION_SET_SWITCH) and len(sync_ids) == 2:
                    group_id, value_id = sync_ids
                    tags_by_event_id[event_id].add((group_id, value_id))
                    value_ids_by_group_id[group_id].add(value_id)
                else:
                    tags_by_event_id[event_id].update((sync_id, 0) for sync_id in sync_ids)
        self.wem_ids_by_sync_id = dict(wem_ids_by_sync_id)
        self.tags_by_wem_id = dict(tags_by_wem_id)
        self.tags_by_event_id = dict(tags_by_event_id)
        self.value_ids_by_group_id = dict(value_ids_by_group_id)
