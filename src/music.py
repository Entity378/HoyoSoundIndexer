# ZZZ plays nearly all of its BGM through one event and picks the track with states.
# So each music-switch leaf becomes a row named after the states on its path, outermost first.

from src.model import Kind, NameMatch
from src.vocabulary import FILLER_STATE_NAMES


def music_branch_matches(index, matches):
    trees_by_id = index.music_trees_by_id
    leaf_node_ids = set()
    path_value_ids = set()
    for tree in trees_by_id.values():
        for value_ids, node_id in tree.leaves:
            leaf_node_ids.add(node_id)
            path_value_ids.update(value_ids)
    path_value_ids.discard(0)
    # The first name of an id is the one the deduped list keeps, so labels spell states like their rows.
    state_name_by_id = {}
    for match in matches:
        if match.hash_id in path_value_ids and match.hash_id not in state_name_by_id:
            state_name_by_id[match.hash_id] = match.name

    state_names_by_node_id = {}

    def visit(tree_id, path, seen_tree_ids):
        for value_ids, node_id in trees_by_id[tree_id].leaves:
            leaf_path = path + value_ids
            if node_id in trees_by_id and node_id not in seen_tree_ids:
                visit(node_id, leaf_path, seen_tree_ids | {node_id})
                continue
            state_names = [state_name_by_id[value_id] for value_id in leaf_path if value_id in state_name_by_id]
            # Default and boolean states only pad the path, so they go unless nothing else names it.
            telling_names = [name for name in state_names if name.lower() not in FILLER_STATE_NAMES]
            state_names = telling_names or state_names
            # The same node reached along two paths keeps its most specific label.
            if len(state_names) > len(state_names_by_node_id.get(node_id, ())):
                state_names_by_node_id[node_id] = state_names

    for tree_id in trees_by_id:
        if tree_id not in leaf_node_ids:
            visit(tree_id, (), {tree_id})

    matches_by_label = {}
    for node_id, state_names in sorted(state_names_by_node_id.items()):
        wem_ids = index.wem_ids_under_node_id.get(node_id)
        if not wem_ids:
            continue
        label = " / ".join(state_names)
        if label not in matches_by_label:
            matches_by_label[label] = NameMatch(label, Kind.MUSIC_BRANCH, [], node_id)
        match = matches_by_label[label]
        match.wem_ids = sorted(wem_ids.union(match.wem_ids))
    return sorted(matches_by_label.values(), key=lambda match: match.name.lower())
