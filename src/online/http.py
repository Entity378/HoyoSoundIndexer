import json
import ssl
import subprocess
import urllib.request

from src.config import hidden_window_kwargs

try:
    import certifi
except ImportError:
    certifi = None

_DEFAULT_GITEA_HOST = "https://git.mero.moe"
# The server caps a page at 1000 entries, and 100 pages bound a server that ignores the page number.
_GITEA_TREE_PAGE = 1000
_GITEA_TREE_MAX_PAGES = 100


def http_get(url, timeout=300):
    # urllib with certifi's bundle, then with the system's, then curl, whichever gets through.
    ca_files = [None]
    if certifi is not None:
        ca_files.insert(0, certifi.where())
    error = None
    for ca_file in ca_files:
        try:
            context = ssl.create_default_context(cafile=ca_file)
            # Some hosts refuse urllib's default agent.
            request = urllib.request.Request(url, headers={"User-Agent": "HoyoSoundIndexer"})
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                return response.read()
        except Exception as e:
            error = e
    try:
        curl = subprocess.run(["curl", "-sfL", url], capture_output=True, timeout=timeout, **hidden_window_kwargs())
        if curl.returncode == 0 and curl.stdout:
            return curl.stdout
        error = curl.stderr.decode("utf-8", "replace")[:200] or "curl failed"
    except (OSError, subprocess.TimeoutExpired) as e:
        error = e
    raise RuntimeError(f"download failed: {url}: {error}")


def parse_json(data):
    return json.loads(data.decode("utf-8", "ignore"))


def gitlab_archive(source, subtree):
    project = source["project"].replace("/", "%2F")
    archive_url = f"https://gitlab.com/api/v4/projects/{project}/repository/archive.tar.gz"
    return http_get(f"{archive_url}?path={subtree}&sha={source['ref']}")


def gitea_raw(source, relative_path):
    host = source.get("host", _DEFAULT_GITEA_HOST)
    return http_get(f"{host}/{source['project']}/raw/branch/{source['ref']}/{relative_path}")


def source_raw(source, relative_path):
    if source.get("host"):
        return gitea_raw(source, relative_path)
    return http_get(f"https://gitlab.com/{source['project']}/-/raw/{source['ref']}/{relative_path}")


def gitea_file_names(source, folder_path):
    # The contents API reads the last commit of every file and times out on the 1700 ZZZ tables.
    # The git trees API walks down from the ref instead, and lists a folder in pages.
    host = source.get("host", _DEFAULT_GITEA_HOST)
    trees_url = f"{host}/api/v1/repos/{source['project']}/git/trees"
    tree_id = source["ref"]
    for folder in folder_path.split("/"):
        tree_ids = {entry["path"]: entry["sha"] for entry in _gitea_tree(trees_url, tree_id) if entry["type"] == "tree"}
        if folder not in tree_ids:
            raise RuntimeError(f"no folder {folder_path} in {source['project']}")
        tree_id = tree_ids[folder]
    return [entry["path"] for entry in _gitea_tree(trees_url, tree_id) if entry["type"] == "blob"]


def _gitea_tree(trees_url, tree_id):
    entries = []
    for page in range(1, _GITEA_TREE_MAX_PAGES + 1):
        document = parse_json(http_get(f"{trees_url}/{tree_id}?page={page}&per_page={_GITEA_TREE_PAGE}"))
        page_entries = document.get("tree") or []
        entries += page_entries
        if not page_entries or not document.get("truncated"):
            break
        # Gitea leaves truncated set up to the last page, so the count tells when the listing is complete.
        total_count = document.get("total_count")
        if total_count and len(entries) >= total_count:
            break
    return entries
