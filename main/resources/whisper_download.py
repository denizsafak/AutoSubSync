import hashlib
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
import platformdirs
import requests

script_dir = os.path.dirname(os.path.abspath(__file__))
WHISPER_RELEASES_API = "https://api.github.com/repos/ggml-org/whisper.cpp/releases?per_page=10"
WHISPER_DOWNLOAD_URL_PREFIX = "https://github.com/ggml-org/whisper.cpp/releases/download/"
BINARY_NAME = "whisper-cli.exe" if platform.system() == "Windows" else "whisper-cli"
CUDA_ARCHIVE_NAME = "whisper-bin-win-cuda-12.4.0-x64.zip"
CUDA_MIN_DRIVER_VERSION = (551, 61)
CUDA_MIN_FREE_BYTES = 2_500_000_000  # ~700 MB archive + ~1.5 GB extracted DLLs + margin
DEFAULT_MODEL_NAME = "ggml-base.bin"
_cuda_session_fallback_reason = None
MODEL_LABELS = {
    "ggml-tiny.bin": "tiny (74 MiB)",
    DEFAULT_MODEL_NAME: "base (141 MiB)",
    "ggml-small.bin": "small (465 MiB)",
    "ggml-small.en.bin": "small.en (465 MiB)",
    "ggml-small.en-tdrz.bin": "small.en-tdrz (465 MiB)",
}


def selected_model(config):
    """Map the stored dropdown value to a known file, including older configs."""
    name = config.get("lapse_whisper_model")
    if isinstance(name, str) and name in MODEL_LABELS:
        return name
    return DEFAULT_MODEL_NAME


def _default_dist_bin_path():
    # A packaged or system-wide PyPI install can be read-only, so downloads fall back to the user's data folder
    return (
        os.path.join(platformdirs.user_data_dir("AutoSubSync", appauthor=False), "whisper")
        if getattr(sys, "frozen", False) or not os.access(script_dir, os.W_OK)
        else os.path.join(script_dir, "whisper")
    )


DIST_BIN_PATH = _default_dist_bin_path()
_INITIAL_DIST_BIN_PATH = DIST_BIN_PATH


def _get_utils_module():
    try:
        import utils
        return utils
    except ImportError:
        try:
            from .. import utils
            return utils
        except ImportError:
            return None


def get_dist_bin_path():
    """Return the active directory for downloaded whisper-cli binaries."""
    # Preserve test or caller overrides applied directly to DIST_BIN_PATH
    if DIST_BIN_PATH != _INITIAL_DIST_BIN_PATH:
        return DIST_BIN_PATH
    utils = _get_utils_module()
    if utils is not None and utils.is_portable_mode():
        portable_dir = utils.get_portable_whisper_bin_dir()
        if portable_dir:
            return portable_dir
    return _default_dist_bin_path()


def get_model_dir():
    """Return the directory where the shared ggml model is stored."""
    if DIST_BIN_PATH != _INITIAL_DIST_BIN_PATH:
        return DIST_BIN_PATH
    utils = _get_utils_module()
    if utils is not None and utils.is_portable_mode():
        portable_model_dir = utils.get_portable_whisper_model_dir()
        if portable_model_dir:
            return portable_model_dir
    return get_dist_bin_path()


def _norm_machine():
    machine = platform.machine().lower()
    if machine in ("x86_64", "x64", "amd64"):
        return "amd64"
    if machine in ("aarch64", "armv8l", "arm64"):
        return "arm64"
    return machine


def is_windows_x64():
    """Return True when running on 64-bit x86 Windows (the only platform with upstream CUDA zips)."""
    return platform.system().lower() == "windows" and _norm_machine() == "amd64"


def get_cuda_bin_path():
    """Return the subdirectory used for the optional CUDA whisper-cli binary and DLLs."""
    return os.path.join(get_dist_bin_path(), "cuda")


def disable_cuda_for_session(reason):
    """Disable CUDA attempts for the rest of this process so failed downloads/runs don't loop."""
    global _cuda_session_fallback_reason
    _cuda_session_fallback_reason = str(reason or "CUDA failed")


def cuda_session_fallback_reason():
    """Return the reason CUDA was disabled for this session, or None if still allowed."""
    return _cuda_session_fallback_reason


def reset_cuda_session_state():
    """Clear any session-level CUDA fallback state (used by tests or after config changes)."""
    global _cuda_session_fallback_reason
    _cuda_session_fallback_reason = None


def cuda_requested(config):
    """Return True when config opts into CUDA Whisper on a supported Windows x64 host."""
    return bool(config and config.get("lapse_whisper_cuda", False)) and is_windows_x64()


def _parse_driver_version(version_str):
    """Parse a driver version string such as '560.94' into a comparable tuple of ints."""
    parts = re.findall(r"\d+", str(version_str or ""))
    if not parts:
        return None
    nums = [int(p) for p in parts[:2]]
    if len(nums) == 1:
        nums.append(0)
    return tuple(nums)


def _find_nvidia_smi():
    """Locate nvidia-smi, checking trusted Windows system paths before PATH to avoid CWD hijacking."""
    candidates = []
    system_root = os.environ.get("SystemRoot")
    if system_root:
        candidates.append(os.path.join(system_root, "System32", "nvidia-smi.exe"))
    program_files = os.environ.get("ProgramFiles")
    if program_files:
        candidates.append(
            os.path.join(program_files, "NVIDIA Corporation", "NVSMI", "nvidia-smi.exe")
        )
    for path in candidates:
        if os.path.isfile(path):
            return path
    found = shutil.which("nvidia-smi")
    if found:
        # Guard against picking up a stray nvidia-smi.exe from the current working directory on Windows
        cwd = os.path.normcase(os.path.abspath(os.getcwd()))
        found_dir = os.path.normcase(os.path.dirname(os.path.abspath(found)))
        if platform.system() != "Windows" or found_dir != cwd:
            return found
    return None


def _subprocess_no_window_kwargs():
    if platform.system() == "Windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def check_cuda_available():
    """Check whether this Windows x64 machine has a compatible NVIDIA GPU and driver for CUDA 12.4.

    Returns:
        Tuple of (is_available: bool, detail: str).
    """
    if not is_windows_x64():
        return False, "CUDA auto-download is only supported on Windows x64"
    nvidia_smi = _find_nvidia_smi()
    if not nvidia_smi:
        return False, "No NVIDIA driver found (nvidia-smi not detected)"
    try:
        proc = subprocess.run(
            [nvidia_smi, "--query-gpu=driver_version,name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
            **_subprocess_no_window_kwargs(),
        )
    except Exception as e:
        return False, f"Failed to query NVIDIA driver: {e}"
    if proc.returncode != 0:
        return False, "No active NVIDIA GPU detected"
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        return False, "No NVIDIA GPU reported by nvidia-smi"
    first = [part.strip() for part in lines[0].split(",", 1)]
    driver_str = first[0]
    gpu_name = first[1] if len(first) > 1 and first[1] else "NVIDIA GPU"
    parsed = _parse_driver_version(driver_str)
    if parsed is None:
        return False, f"Could not parse NVIDIA driver version '{driver_str}'"
    if parsed < CUDA_MIN_DRIVER_VERSION:
        min_str = f"{CUDA_MIN_DRIVER_VERSION[0]}.{CUDA_MIN_DRIVER_VERSION[1]}"
        return (
            False,
            f"NVIDIA driver {driver_str} is older than {min_str} required for CUDA 12.4",
        )
    return True, f"{gpu_name} (driver {driver_str})"


def _verify_cli_executable(cli_path):
    """Run a quick '--help' check to confirm the whisper-cli binary and its DLLs load cleanly."""
    if not cli_path or not os.path.isfile(cli_path):
        return False
    try:
        proc = subprocess.run(
            [cli_path, "--help"],
            capture_output=True,
            timeout=10,
            **_subprocess_no_window_kwargs(),
        )
        return proc.returncode == 0
    except Exception:
        return False


def get_archive_filename(use_cuda=False):
    system = platform.system().lower()
    machine = _norm_machine()
    if use_cuda and system == "windows" and machine == "amd64":
        return CUDA_ARCHIVE_NAME
    os_arch_map = {
        "windows": {
            "amd64": "whisper-bin-x64.zip",
            "arm64": "whisper-bin-win-cpu-arm64.zip",
        },
        "linux": {
            "amd64": "whisper-bin-ubuntu-x64.tar.gz",
            "arm64": "whisper-bin-ubuntu-arm64.tar.gz",
        },
    }
    try:
        return os_arch_map[system][machine]
    except KeyError:
        raise ValueError(f"Unsupported {system} ({machine}) architecture for whisper-cli auto-download")


def installed_cli(use_cuda=False):
    """Return path to an installed whisper-cli binary, or None if not found."""
    if use_cuda:
        if not is_windows_x64():
            return None
        cuda_cli = os.path.join(get_cuda_bin_path(), BINARY_NAME)
        return cuda_cli if os.path.isfile(cuda_cli) else None
    local_cli = os.path.join(get_dist_bin_path(), BINARY_NAME)
    if os.path.isfile(local_cli):
        if os.name != "nt" and not os.access(local_cli, os.X_OK):
            try:
                os.chmod(
                    local_cli,
                    os.stat(local_cli).st_mode
                    | stat.S_IXUSR
                    | stat.S_IXGRP
                    | stat.S_IXOTH,
                )
            except OSError:
                pass
        return local_cli
    found = shutil.which(BINARY_NAME)
    if found:
        return found
    if platform.system() == "Darwin":
        for candidate in ("/opt/homebrew/bin/whisper-cli", "/usr/local/bin/whisper-cli"):
            if os.path.isfile(candidate):
                return candidate
    return None


def installed_model(model_name=DEFAULT_MODEL_NAME):
    """Return path to the downloaded whisper ggml model, or None if missing."""
    model_path = os.path.join(get_model_dir(), model_name)
    return model_path if os.path.isfile(model_path) and os.path.getsize(model_path) > 0 else None


def needs_download(model_name=DEFAULT_MODEL_NAME, use_cuda=False):
    """Return True if either whisper-cli or the ggml model is not yet installed."""
    if use_cuda and _cuda_session_fallback_reason is None:
        cuda_ok, _ = check_cuda_available()
        if cuda_ok:
            return not (installed_cli(use_cuda=True) and installed_model(model_name))
    return not (installed_cli() and installed_model(model_name))


def _resolve_cli_asset(archive_name):
    """Return (download_url, expected_sha256_or_None) for an official whisper.cpp release asset."""
    resp = requests.get(WHISPER_RELEASES_API, timeout=15)
    resp.raise_for_status()
    for release in resp.json():
        for asset in release.get("assets", []):
            url = asset.get("browser_download_url")
            if asset.get("name") == archive_name and url:
                if not url.startswith(WHISPER_DOWNLOAD_URL_PREFIX):
                    raise RuntimeError(f"Unexpected download URL for {archive_name}: {url}")
                digest = str(asset.get("digest") or "")
                sha = digest[len("sha256:"):].lower() if digest.startswith("sha256:") else ""
                if not re.fullmatch(r"[0-9a-f]{64}", sha):
                    sha = None
                return url, sha
    raise RuntimeError(f"Could not find {archive_name} in recent whisper.cpp releases")


def _resolve_cli_asset_url(archive_name):
    url, _ = _resolve_cli_asset(archive_name)
    return url


def _is_runtime_file(filename):
    base = os.path.basename(filename)
    if not base or base in (".", "..") or "/" in base or "\\" in base:
        return False
    if base == BINARY_NAME:
        return True
    if platform.system() == "Windows":
        return base.lower().endswith(".dll")
    return ".so" in base


def _download_response_to_file(response, dest_path, progress_cb=None, expected_sha256=None):
    """Stream an HTTP response directly to disk, verifying size and optional SHA-256."""
    try:
        total = int(response.headers.get("content-length") or 0)
    except (AttributeError, TypeError, ValueError):
        total = 0

    downloaded = 0
    last_pct = -1
    hasher = hashlib.sha256() if expected_sha256 else None
    if progress_cb is not None:
        progress_cb(0 if total > 0 else -1)
        if total > 0:
            last_pct = 0

    wrote_chunks = False
    with open(dest_path, "wb") as out:
        for chunk in response.iter_content(chunk_size=262144):
            if not chunk:
                continue
            wrote_chunks = True
            out.write(chunk)
            if hasher is not None:
                hasher.update(chunk)
            downloaded += len(chunk)
            if progress_cb is not None and total > 0:
                pct = min(100, int(downloaded * 100 / total))
                if pct != last_pct:
                    last_pct = pct
                    progress_cb(pct)
        if not wrote_chunks:
            content = getattr(response, "content", b"")
            if isinstance(content, (bytes, bytearray)) and content:
                out.write(content)
                if hasher is not None:
                    hasher.update(content)
                downloaded = len(content)

    if total > 0 and downloaded < total:
        raise RuntimeError(
            f"Incomplete download: received {downloaded} of {total} bytes"
        )
    if hasher is not None:
        actual = hasher.hexdigest().lower()
        if actual != expected_sha256.lower():
            raise RuntimeError(
                f"SHA-256 mismatch for downloaded archive (expected {expected_sha256[:12]}..., got {actual[:12]}...)"
            )
    if progress_cb is not None and total <= 0:
        progress_cb(100)


def download_cli(log_cb=None, progress_cb=None, *, use_cuda=False):
    """Download and extract whisper-cli and its shared libraries into the target bin directory."""
    if platform.system() == "Darwin":
        existing = installed_cli()
        if existing:
            return existing
        raise RuntimeError(
            "whisper-cli auto-download is not available on macOS. "
            "Install it with 'brew install whisper-cpp' and try again."
        )

    if progress_cb is not None:
        progress_cb(-1)
    archive_name = get_archive_filename(use_cuda=use_cuda)
    dist_bin_path = os.path.normpath(
        get_cuda_bin_path() if use_cuda else get_dist_bin_path()
    )
    os.makedirs(dist_bin_path, exist_ok=True)
    if use_cuda:
        free_bytes = shutil.disk_usage(dist_bin_path).free
        if free_bytes < CUDA_MIN_FREE_BYTES:
            free_gb = free_bytes / (1024 ** 3)
            raise RuntimeError(
                f"Insufficient free disk space for CUDA whisper-cli ({free_gb:.1f} GiB free, ~2.5 GiB required)"
            )

    url, expected_sha256 = _resolve_cli_asset(archive_name)
    if log_cb:
        log_cb(f"Downloading whisper-cli ({archive_name})...")

    staging = dist_bin_path + ".cli.new"
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    archive_path = dist_bin_path + ".archive.tmp"

    try:
        with requests.get(url, stream=True, timeout=300 if use_cuda else 120) as response:
            response.raise_for_status()
            _download_response_to_file(
                response,
                archive_path,
                progress_cb=progress_cb,
                expected_sha256=expected_sha256,
            )
        if progress_cb is not None:
            progress_cb(-1)  # Extraction phase (indeterminate)

        if archive_name.endswith(".tar.gz") or archive_name.endswith(".tgz"):
            deferred_links = []
            with tarfile.open(archive_path, mode="r:gz") as tar:
                for member in tar.getmembers():
                    if not _is_runtime_file(member.name):
                        continue
                    base = os.path.basename(member.name)
                    dest = os.path.join(staging, base)
                    if member.issym() or member.islnk():
                        target_base = os.path.basename(member.linkname)
                        if os.path.exists(dest) or os.path.islink(dest):
                            os.unlink(dest)
                        try:
                            os.symlink(target_base, dest)
                        except OSError:
                            # Filesystems such as FAT32/exFAT disallow symlinks; resolve via copy after extraction
                            deferred_links.append((dest, target_base))
                    elif member.isfile():
                        if os.path.islink(dest):
                            os.unlink(dest)
                        f = tar.extractfile(member)
                        if f is not None:
                            with open(dest, "wb") as out:
                                shutil.copyfileobj(f, out)
                            if base == BINARY_NAME:
                                os.chmod(
                                    dest,
                                    os.stat(dest).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH,
                                )
            if deferred_links:
                link_map = {os.path.basename(dest): target for dest, target in deferred_links}
                for dest, target_base in deferred_links:
                    seen = set()
                    cur = target_base
                    while cur in link_map and cur not in seen:
                        seen.add(cur)
                        cur = link_map[cur]
                    target_path = os.path.join(staging, cur)
                    if os.path.isfile(target_path) and not os.path.exists(dest):
                        shutil.copy2(target_path, dest)
        elif archive_name.endswith(".zip"):
            with zipfile.ZipFile(archive_path) as zf:
                for info in zf.infolist():
                    if info.is_dir() or not _is_runtime_file(info.filename):
                        continue
                    base = os.path.basename(info.filename)
                    dest = os.path.join(staging, base)
                    with zf.open(info) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)

        cli_staged = os.path.join(staging, BINARY_NAME)
        if not os.path.isfile(cli_staged) or os.path.getsize(cli_staged) == 0:
            raise RuntimeError(f"Downloaded archive {archive_name} did not contain {BINARY_NAME}")

        for entry in os.listdir(staging):
            src = os.path.join(staging, entry)
            dst = os.path.join(dist_bin_path, entry)
            if os.path.islink(dst) or os.path.isfile(dst):
                os.unlink(dst)
            shutil.move(src, dst)
        return os.path.join(dist_bin_path, BINARY_NAME)
    finally:
        if os.path.exists(archive_path):
            try:
                os.unlink(archive_path)
            except OSError:
                pass
        shutil.rmtree(staging, ignore_errors=True)


def download_model(model_name=DEFAULT_MODEL_NAME, log_cb=None, progress_cb=None):
    """Stream-download the whisper ggml model into the active model dir atomically."""
    model_dir = get_model_dir()
    os.makedirs(model_dir, exist_ok=True)
    dest = os.path.join(model_dir, model_name)
    part = dest + ".part"
    # The upstream whisper.cpp downloader hosts tinydiarize models separately.
    repo = (
        "akashmjn/tinydiarize-whisper.cpp"
        if model_name == "ggml-small.en-tdrz.bin"
        else "ggerganov/whisper.cpp"
    )
    url = f"https://huggingface.co/{repo}/resolve/main/{model_name}"
    if log_cb:
        log_cb(f"Downloading Whisper model: {MODEL_LABELS.get(model_name, model_name)}...")

    try:
        with requests.get(url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            try:
                total = int(resp.headers.get("content-length") or 0)
            except (AttributeError, TypeError, ValueError):
                total = 0
            downloaded = 0
            last_pct = -1
            last_log_pct = -25
            if progress_cb is not None:
                progress_cb(0 if total > 0 else -1)
            with open(part, "wb") as f:
                for chunk in resp.iter_content(chunk_size=262144):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = min(100, int(downloaded * 100 / total))
                            if progress_cb is not None and pct != last_pct:
                                last_pct = pct
                                progress_cb(pct)
                            if log_cb and pct >= last_log_pct + 25:
                                last_log_pct = pct
                                log_cb(
                                    f"Downloading {model_name}: {pct}% "
                                    f"({downloaded // (1024 * 1024)} / {total // (1024 * 1024)} MB)"
                                )
            if total > 0 and downloaded < total:
                raise RuntimeError(
                    f"Incomplete download for {model_name}: received {downloaded} of {total} bytes"
                )
            if progress_cb is not None and total <= 0:
                progress_cb(100)
        os.replace(part, dest)
        if log_cb:
            log_cb(f"Whisper model saved to {dest}")
    except Exception:
        if os.path.exists(part):
            os.unlink(part)
        raise
    return dest


def ensure_whisper(
    log_cb=None, progress_cb=None, *, model_name=DEFAULT_MODEL_NAME, use_cuda=False
):
    """Ensure both whisper-cli and the selected ggml model are available.

    Only called when the user enables the Whisper option for LAPSE.
    When ``use_cuda=True`` on Windows x64, verifies NVIDIA driver compatibility,
    downloads/validates the CUDA build, and falls back to CPU on any failure.
    Returns (cli_path, model_path).
    """
    cli_path = None
    if use_cuda:
        if _cuda_session_fallback_reason is not None:
            if log_cb:
                log_cb(
                    f"Skipping CUDA whisper-cli ({_cuda_session_fallback_reason}); using CPU."
                )
        else:
            cuda_ok, detail = check_cuda_available()
            if not cuda_ok:
                if log_cb:
                    log_cb(
                        f"CUDA unavailable ({detail}); falling back to CPU whisper-cli."
                    )
            else:
                if log_cb:
                    log_cb(f"CUDA GPU detected: {detail}")
                candidate = installed_cli(use_cuda=True)
                downloaded_fresh = False
                if not candidate:
                    try:
                        candidate = download_cli(
                            log_cb=log_cb, progress_cb=progress_cb, use_cuda=True
                        )
                        downloaded_fresh = True
                    except Exception as e:
                        disable_cuda_for_session(f"download failed: {e}")
                        if log_cb:
                            log_cb(
                                f"CUDA whisper-cli download failed ({e}); falling back to CPU."
                            )
                        candidate = None
                if candidate:
                    if _verify_cli_executable(candidate):
                        cli_path = candidate
                        if log_cb:
                            log_cb(f"CUDA whisper-cli ready: {cli_path}")
                    else:
                        disable_cuda_for_session("binary verification failed")
                        if downloaded_fresh:
                            shutil.rmtree(get_cuda_bin_path(), ignore_errors=True)
                        if log_cb:
                            log_cb(
                                "CUDA whisper-cli failed verification; falling back to CPU."
                            )

    if not cli_path:
        cli_path = installed_cli()
        if not cli_path:
            cli_path = download_cli(log_cb=log_cb, progress_cb=progress_cb)
            if log_cb:
                log_cb(f"whisper-cli ready: {cli_path}")

    model_path = installed_model(model_name)
    if not model_path:
        model_path = download_model(model_name, log_cb=log_cb, progress_cb=progress_cb)
    return cli_path, model_path
