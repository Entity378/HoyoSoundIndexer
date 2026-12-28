# Helpers for game tables whose field names are obfuscated, so values are found by walking everything.


def walk_strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from walk_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk_strings(value)


def walk_scalars(node):
    # HSR wraps its text hashes as {"Hash": n}, so nested integers count too.
    if isinstance(node, (str, int)) and not isinstance(node, bool):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from walk_scalars(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk_scalars(value)


def table_rows(document):
    # ZZZ wraps its rows in a single top-level key, other tables are lists or keyed by id.
    rows = document
    if isinstance(document, dict):
        rows = list(document.values())
        if rows and isinstance(rows[0], list):
            rows = rows[0]
    return [row for row in rows or [] if isinstance(row, dict)]
