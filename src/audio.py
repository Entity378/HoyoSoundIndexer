import io
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath
from shutil import which

from src.config import config_dir, hidden_window_kwargs
from src.online.http import http_get, parse_json

# vgmstream is not bundled: the latest release is downloaded once into the tools folder.
_VGMSTREAM_RELEASE_API = "https://api.github.com/repos/vgmstream/vgmstream/releases/latest"
_VGMSTREAM_ASSETS = {"win32": "vgmstream-win64.zip", "linux": "vgmstream-linux.zip", "darwin": "vgmstream-mac.zip"}
_VGMSTREAM_EXE = "vgmstream-cli.exe" if sys.platform == "win32" else "vgmstream-cli"
_CONVERT_TIMEOUT = 60
_DOWNLOAD_TIMEOUT = 180
_PROGRESS_EVERY_WEMS = 8


def extract_wem_bytes(location):
    with open(location.file_path, "rb") as f:
        f.seek(location.offset)
        return f.read(location.size)


def export_wems(jobs, out_folder, progress=None, cancel=None):
    out_folder = Path(out_folder)
    out_folder.mkdir(parents=True, exist_ok=True)
    written_count = failed_count = 0
    used_names = set()
    for done, (stem, location) in enumerate(jobs, 1):
        if cancel and cancel():
            break
        # Two jobs with one stem, a bank stub and the streamed file of one wem, get _2, _3 and so on.
        name = stem
        number = 2
        while name.lower() in used_names:
            name = f"{stem}_{number}"
            number += 1
        used_names.add(name.lower())
        try:
            (out_folder / f"{name}.wem").write_bytes(extract_wem_bytes(location))
            written_count += 1
        except OSError:
            failed_count += 1
        if progress and (done % _PROGRESS_EVERY_WEMS == 1 or done == len(jobs)):
            progress(done, len(jobs), f"Exporting {done:,} of {len(jobs):,}...")
    return written_count, failed_count


def safe_file_stem(name):
    name = name.strip()
    if name.lower().endswith(".wem"):
        name = name[:-4]
    name = re.sub(r"[\\/]+", "_", name)
    name = re.sub(r'[<>:"|?*\x00-\x1f]+', "_", name)
    return name.strip(" ._")[:80] or "wem"


def _vgmstream_folder():
    return config_dir() / "tools" / "vgmstream"


def find_vgmstream():
    override = os.environ.get("HSI_VGMSTREAM")
    if override and Path(override).is_file():
        return override
    folders = [_vgmstream_folder()]
    if getattr(sys, "frozen", False):
        exe_folder = Path(sys.executable).parent
        folders += [exe_folder, exe_folder / "vgmstream"]
    if sys.platform == "win32":
        data_folder = Path(os.environ.get("LOCALAPPDATA", ""))
    else:
        data_folder = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    folders.append(data_folder / "XXAR" / "tools" / "audio" / "vgmstream")
    for folder in folders:
        if (folder / _VGMSTREAM_EXE).is_file():
            return str(folder / _VGMSTREAM_EXE)
    return which("vgmstream-cli")


def download_vgmstream(progress):
    asset_name = _VGMSTREAM_ASSETS.get(sys.platform)
    if not asset_name:
        raise RuntimeError(f"no vgmstream build for {sys.platform}")
    progress(0, 1, "Looking up the latest vgmstream release...")
    release = parse_json(http_get(_VGMSTREAM_RELEASE_API))
    tag = release.get("tag_name", "?")
    assets = {asset["name"]: asset for asset in release.get("assets", [])}
    if asset_name not in assets:
        raise RuntimeError(f"{asset_name} missing from vgmstream {tag}")
    asset = assets[asset_name]
    progress(0, 1, f"Downloading vgmstream {tag} ({asset['size'] // 1000000} MB)...")
    archive_bytes = http_get(asset["browser_download_url"], timeout=_DOWNLOAD_TIMEOUT)

    folder = _vgmstream_folder()
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
        # The zip has its own top folder, so only the files next to the exe are kept, flattened.
        exe_folders = [PurePosixPath(name).parent for name in names if PurePosixPath(name).name == _VGMSTREAM_EXE]
        if not exe_folders:
            raise RuntimeError(f"{_VGMSTREAM_EXE} not found inside {asset_name}")
        for name in names:
            path = PurePosixPath(name)
            if path.parent == exe_folders[0]:
                (folder / path.name).write_bytes(archive.read(name))
    exe_path = folder / _VGMSTREAM_EXE
    if sys.platform != "win32":
        exe_path.chmod(0o755)
    progress(1, 1, f"vgmstream {tag} ready")
    return str(exe_path)


def wem_to_wav(wem_bytes, vgmstream, out_folder, stem):
    wem_path = Path(out_folder) / f"{stem}.wem"
    wav_path = Path(out_folder) / f"{stem}.wav"
    wem_path.write_bytes(wem_bytes)
    command = [vgmstream, "-o", str(wav_path), str(wem_path)]
    result = subprocess.run(command, capture_output=True, timeout=_CONVERT_TIMEOUT, **hidden_window_kwargs())
    if result.returncode != 0 or not wav_path.exists():
        raise RuntimeError(result.stderr.decode(errors="replace")[:300] or "vgmstream failed")
    return str(wav_path)
