import re

from src.vocabulary import VO_CATEGORIES

_LEAF_CATEGORIES = "|".join(sorted((category.lower() for category in VO_CATEGORIES), key=len, reverse=True))
# These run on lowercased bytes: without IGNORECASE they are three times faster.
VO_PREFIX_RE = re.compile(rb"(?<![0-9a-z_/\\])vo_[0-9a-z_]+(?:[/\\][0-9a-z_]+)*[/\\]")
VO_PATH_RE = re.compile(rb"(?<![0-9a-z_/\\])vo_[0-9a-z_]+(?:[/\\][0-9a-z_]+)+")
VO_LEAF_RE = re.compile(rf"(?<![0-9a-z_/])(?:{_LEAF_CATEGORIES})_[0-9a-z_]{{2,150}}".encode())


def is_voice_file_path(text):
    return text.lower().endswith(".wem") and 5 <= len(text) < 300


def voice_tail(path, suffix):
    # Not lowercased here: callers hash the lowercase path and display the original one.
    stem = path[:-4] if path.lower().endswith(".wem") else path
    return f"{stem}{suffix}.wem".encode()


def split_voice_path(path):
    cut = max(path.rfind("\\"), path.rfind("/"))
    if cut < 0:
        return "", path
    return path[:cut], path[cut + 1:]
