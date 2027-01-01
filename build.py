import sys
import os
import subprocess
import platform
import zipfile
import tarfile
import importlib
import json
import ast
import shutil
import urllib.request
import stat

# =============================================================================
# Constants and Configuration
# =============================================================================

script_dir = os.path.dirname(os.path.abspath(__file__))
os.chdir(script_dir)

CURRENT_PLATFORM = platform.system()
IS_WINDOWS = CURRENT_PLATFORM == "Windows"
IS_MACOS = CURRENT_PLATFORM == "Darwin"
IS_LINUX = CURRENT_PLATFORM == "Linux"

# AppImage tool URL for Linux
APPIMAGETOOL_URL = "https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage"

# Minimum version of the maintained `soundfile` package whose wheels bundle
# libsndfile for every supported platform, including Apple Silicon.
SOUNDFILE_MIN_VERSION = "0.13.1"

# Add main directory to Python path to import constants and utils
sys.path.insert(0, os.path.join(script_dir, "main"))

from linux_packaging import build_deb, build_desktop_entry  # noqa: E402

UV_PATH = shutil.which("uv")
USE_UV = UV_PATH is not None


def get_venv_dir():
    """Detect existing virtual environment directory or default appropriately."""
    # 1. Check if running inside active virtualenv
    env_dir = os.environ.get("VIRTUAL_ENV")
    if env_dir and os.path.exists(env_dir):
        return env_dir
    # 2. Check local directories: .venv or venv
    if os.path.exists(".venv"):
        return ".venv"
    if os.path.exists("venv"):
        return "venv"
    # 3. Default for new creations: prefer .venv if using uv, else venv
    return ".venv" if USE_UV else "venv"


def get_venv_python():
    """Return the path to the Python executable in the local venv."""
    vdir = get_venv_dir()
    if IS_WINDOWS:
        py = os.path.join(vdir, "Scripts", "python.exe")
        if os.path.exists(py):
            return py
        return os.path.join(vdir, "Scripts", "python")
    return os.path.join(vdir, "bin", "python")


def get_venv_pyinstaller():
    """Return the path to pyinstaller in the local venv."""
    vdir = get_venv_dir()
    if IS_WINDOWS:
        exe = os.path.join(vdir, "Scripts", "pyinstaller.exe")
        return exe if os.path.exists(exe) else os.path.join(vdir, "Scripts", "pyinstaller")
    return os.path.join(vdir, "bin", "pyinstaller")


def get_arch():
    """Get normalized architecture name for file naming.

    Returns:
        tuple: (arch, native_arch) where arch is the normalized name (amd64/arm64)
               and native_arch is the platform's native name (x86_64/aarch64)
    """
    native_arch = platform.machine().lower()
    if native_arch in ("x86_64", "amd64"):
        return "amd64", "x86_64"
    elif native_arch in ("aarch64", "arm64"):
        return "arm64", "aarch64"
    else:
        return native_arch, native_arch


def check_modules():
    if USE_UV:
        print(f"Package manager: 'uv' detected at {UV_PATH}")
        return

    required_modules = ["venv"]
    for module in required_modules:
        try:
            importlib.import_module(module)
        except ImportError:
            sys.stderr.write(
                f"Module '{module}' is not installed. Please install it or install 'uv' (https://docs.astral.sh/uv/).\n"
            )
            sys.stderr.write("Install uv: curl -LsSf https://astral.sh/uv/install.sh | sh\n")
            sys.stderr.write("Debian/Ubuntu: sudo apt-get install python3-pip python3-venv\n")
            sys.stderr.write("Arch Linux: sudo pacman -S python python-pip uv\n")
            sys.stderr.write("Fedora: sudo dnf install python3-pip python3-venv uv\n")
            sys.stderr.write("macOS: brew install uv python3\n")
            sys.exit(1)

    try:
        importlib.import_module("pip")
    except ImportError:
        try:
            importlib.import_module("ensurepip")
        except ImportError:
            sys.stderr.write(
                "Neither 'pip', 'ensurepip', nor 'uv' was found.\n"
                "Please install uv (https://docs.astral.sh/uv/) or python3-pip.\n"
            )
            sys.exit(1)

    print("All required modules are installed.")


def create_virtualenv():
    vdir = get_venv_dir()
    vpy = get_venv_python()
    if not os.path.exists(vpy):
        print(f"Creating virtual environment at '{vdir}'...")
        if USE_UV:
            completed_process = subprocess.run(
                [UV_PATH, "venv", "--python", sys.executable, vdir], text=True
            )
        else:
            completed_process = subprocess.run(
                [sys.executable, "-m", "venv", vdir], text=True
            )
        if completed_process.returncode != 0:
            print("Error creating virtual environment.")
            sys.exit(completed_process.returncode)
        print("Virtual environment created.")
    else:
        print(f"Virtual environment already exists at '{vdir}'. Skipping creation.")


def _run_dependency_install(cmd):
    if USE_UV and IS_MACOS and get_arch()[0] == "amd64":
        # The Intel release runner is newer than Ventura. Without a target,
        # uv can select macOS 14 wheels for both Qt and NumPy (issue #109).
        env = os.environ.copy()
        env.setdefault("MACOSX_DEPLOYMENT_TARGET", "13.4")
        cmd = cmd + ["--python-platform", "x86_64-apple-darwin"]
        return subprocess.run(cmd, text=True, env=env)
    return subprocess.run(cmd, text=True)


def install_requirements():
    print("Installing requirements from pyproject.toml...")
    venv_python = get_venv_python()
    vdir = get_venv_dir()
    if USE_UV:
        cmd = [UV_PATH, "pip", "install", "--python", venv_python, "-e", ".[dev]", "--upgrade"]
        if IS_MACOS and get_arch()[0] == "amd64":
            # Skip newer, incompatible source releases when choosing wheels.
            cmd += ["--only-binary", "PyQt6", "--only-binary", "numpy"]
    else:
        pip_executable = (
            os.path.join(vdir, "Scripts", "pip.exe")
            if IS_WINDOWS
            else os.path.join(vdir, "bin", "pip")
        )
        if os.path.exists(pip_executable):
            cmd = [pip_executable, "install", "-e", ".[dev]", "--upgrade"]
        else:
            cmd = [venv_python, "-m", "pip", "install", "-e", ".[dev]", "--upgrade"]
    completed_process = _run_dependency_install(cmd)
    if completed_process.returncode != 0:
        print("Error installing requirements.")
        sys.exit(completed_process.returncode)
    force_reinstall_modern_soundfile()
    print("Requirements installed.")


def force_reinstall_modern_soundfile():
    """Ensure the maintained ``soundfile`` package provides ``soundfile.py``.

    ``autosubsync`` still depends on the abandoned ``PySoundFile``
    distribution, whose platform-independent wheel omits libsndfile and can
    shadow the maintained package in long-lived virtual environments.
    Reinstalling ``soundfile`` last guarantees that its module and bundled
    libsndfile binaries win over the legacy files on every platform.
    """
    print(f"Ensuring soundfile>={SOUNDFILE_MIN_VERSION} is installed...")
    venv_python = get_venv_python()
    requirement = f"soundfile>={SOUNDFILE_MIN_VERSION}"

    if USE_UV:
        cmd = [
            UV_PATH,
            "pip",
            "install",
            "--python",
            venv_python,
            "--force-reinstall",
            "--no-deps",
            requirement,
        ]
    else:
        vdir = get_venv_dir()
        pip_executable = (
            os.path.join(vdir, "Scripts", "pip.exe")
            if IS_WINDOWS
            else os.path.join(vdir, "bin", "pip")
        )
        if os.path.exists(pip_executable):
            cmd = [
                pip_executable,
                "install",
                "--force-reinstall",
                "--no-deps",
                requirement,
            ]
        else:
            cmd = [
                venv_python,
                "-m",
                "pip",
                "install",
                "--force-reinstall",
                "--no-deps",
                requirement,
            ]

    completed_process = _run_dependency_install(cmd)
    if completed_process.returncode != 0:
        print("Error installing the maintained soundfile package.")
        sys.exit(completed_process.returncode)
    print("soundfile is ready.")


def remove_webrtcvad_hook():
    vdir = get_venv_dir()
    found = False
    for root, dirs, files in os.walk(vdir):
        if "hook-webrtcvad.py" in files:
            hook_path = os.path.join(root, "hook-webrtcvad.py")
            try:
                os.remove(hook_path)
                print(f"Removed problematic PyInstaller hook: {hook_path}")
                found = True
            except Exception as e:
                print(f"Failed to remove {hook_path}: {e}")
    if not found:
        print("hook-webrtcvad.py not found in venv, skipping.")


def ensure_ffmpeg():
    apps = ["ffmpeg", "ffprobe"]
    exe = ".exe" if IS_WINDOWS else ""
    ffmpeg_dir = "main/resources/ffmpeg-bin"
    if not all(os.path.exists(os.path.join(ffmpeg_dir, app + exe)) for app in apps):
        print("FFmpeg executables not found, running ffmpeg_download.py...")
        python_executable = get_venv_python()
        if not os.path.exists(python_executable):
            python_executable = sys.executable
        if (
            subprocess.run(
                [python_executable, "main/resources/ffmpeg_download.py"], text=True
            ).returncode
            != 0
        ):
            print("Error downloading FFmpeg.")
            sys.exit(1)
        print("FFmpeg downloaded.")
    else:
        print("FFmpeg executables already exist. Skipping download.")


def ensure_lapse():
    python_executable = get_venv_python()
    if not os.path.exists(python_executable):
        python_executable = sys.executable
    if (
        subprocess.run(
            [python_executable, "main/resources/lapse_download.py"], text=True
        ).returncode
        != 0
    ):
        print("Error downloading Lapse.")
        sys.exit(1)
    print("Lapse is up to date.")


def get_version_info(module_name):
    """Return a version information of package using the venv Python."""
    python_executable = get_venv_python()
    if not os.path.exists(python_executable):
        python_executable = sys.executable
    try:
        result = subprocess.run(
            [
                python_executable,
                "-c",
                f"import importlib.metadata; print(importlib.metadata.version('{module_name}'))",
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        else:
            return "0.0"
    except Exception:
        return "0.0"


def get_autosubsync_version():
    try:
        with open(os.path.join("main", "VERSION"), "r") as f:
            version = f.read().strip()
            print("Detected AutoSubSync version: " + version)
            return version
    except Exception as e:
        print(f"Error reading AutoSubSync version: {e}")
        return "unknown"


def get_ffmpeg_version():
    try:
        ffmpeg_path = os.path.join("main", "resources", "ffmpeg-bin", "ffmpeg.exe")
        result = subprocess.run(
            [ffmpeg_path, "-version"], capture_output=True, text=True
        )
        first_line = result.stdout.split("\n")[0]
        # Extract version number from "ffmpeg version X.X.X-static"
        version_part = first_line.split(" ")[2]  # Get the third part
        version = version_part.split("-")[0]  # Remove "-static" or other suffixes
        print("Detected FFmpeg version: " + version)
        return version
    except:
        return "unknown"


def get_sync_tools_names_from_constants():
    """Parse constants.py using ast to extract SYNC_TOOLS dictionary top-level keys as a list of tool names."""
    constants_path = os.path.join(script_dir, "main", "constants.py")
    with open(constants_path, "r", encoding="utf-8") as f:
        content = f.read()
    tree = ast.parse(content, filename=constants_path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "SYNC_TOOLS":
                    if isinstance(node.value, ast.Dict):
                        tool_names = []
                        for key in node.value.keys:
                            if isinstance(key, ast.Constant) and isinstance(
                                key.value, str
                            ):
                                tool_names.append(key.value)
                        return tool_names
    return []


def get_sync_tools_versions():
    """Get versions of sync tools by parsing constants.py for tool names and using get_version_info or the version field for executables. Also extract github url if present."""
    constants_path = os.path.join(script_dir, "main", "constants.py")
    with open(constants_path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=constants_path)
    sync_tools = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id == "SYNC_TOOLS" for t in node.targets
            )
            and isinstance(node.value, ast.Dict)
        ):
            for key, value in zip(node.value.keys, node.value.values):
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and isinstance(value, ast.Dict)
                ):
                    tool_name = key.value
                    tool_type = tool_version = github_url = None
                    for k, v in zip(value.keys, value.values):
                        if isinstance(k, ast.Constant):
                            if k.value == "type" and isinstance(v, ast.Constant):
                                tool_type = v.value
                            elif k.value == "version" and isinstance(v, ast.Constant):
                                tool_version = v.value
                            elif k.value == "github" and isinstance(v, ast.Constant):
                                github_url = v.value
                    lapse_file = "main/resources/lapse/lapse" + (".exe" if IS_WINDOWS else "")
                    if tool_name == "lapse" and os.path.exists(lapse_file):
                        tool_version = subprocess.run(
                            [lapse_file, "--version"],
                            capture_output=True,
                            text=True,
                        ).stdout.strip()
                    sync_tools[tool_name] = {
                        "version": (
                            tool_version
                            if tool_type == "executable" and tool_version
                            else get_version_info(tool_name)
                        )
                    }
                    if github_url:
                        sync_tools[tool_name]["github"] = github_url
    for tool_name, info in sync_tools.items():
        print(f"Detected {tool_name} version: {info['version']}")
        if "github" in info:
            print(f"  GitHub: {info['github']}")
    return sync_tools


def check_versions():
    if IS_WINDOWS:
        versions = {
            "AutoSubSync": get_autosubsync_version(),
            "ffmpeg": get_ffmpeg_version(),
        }

        # Add sync tools versions
        sync_tools_versions = get_sync_tools_versions()
        if sync_tools_versions:
            versions["sync_tools"] = sync_tools_versions

        print("Writing versions to 'versions.json'...")
        with open(os.path.join("main", "resources", "versions.json"), "w") as f:
            json.dump(versions, f, indent=2)
    else:
        print("Skipping version check for non-Windows platform.")


def fix_macos_dylib_versions():
    """Fix macOS dylibs that lack proper SDK version info to prevent PyInstaller warnings."""
    if not IS_MACOS:
        return

    print("Checking for problematic macOS dylibs...")

    # Find dylibs in the virtual environment and resources that may lack version info
    search_dirs = [
        os.path.join(script_dir, get_venv_dir(), "lib"),
        os.path.join(script_dir, "main", "resources"),
    ]

    # Find all dylib files
    problematic_dylibs = []
    for sdir in search_dirs:
        if not os.path.exists(sdir):
            continue
        for root, dirs, files in os.walk(sdir):
            for file in files:
                if file.endswith(".dylib"):
                    dylib_path = os.path.join(root, file)
                    # Check if the dylib has version info
                    try:
                        result = subprocess.run(
                            ["otool", "-l", dylib_path], capture_output=True, text=True
                        )
                        # Check for LC_BUILD_VERSION or LC_VERSION_MIN_MACOSX
                        if (
                            "LC_BUILD_VERSION" not in result.stdout
                            and "LC_VERSION_MIN_MACOSX" not in result.stdout
                        ):
                            problematic_dylibs.append(dylib_path)
                    except Exception as e:
                        print(f"  Warning: Error checking {dylib_path}: {e}")

    if not problematic_dylibs:
        print("No problematic dylibs found.")
        return

    print(
        f"Found {len(problematic_dylibs)} dylib(s) without version info. Attempting to fix..."
    )

    for dylib_path in problematic_dylibs:
        try:
            # Use vtool to add version info (available on macOS 11+)
            # This adds LC_BUILD_VERSION with macOS 10.13 as minimum
            result = subprocess.run(
                [
                    "vtool",
                    "-set-build-version",
                    "macos",
                    "10.13",
                    "10.13",
                    "-replace",
                    "-output",
                    dylib_path,
                    dylib_path,
                ],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                print(f"  Fixed: {os.path.basename(dylib_path)}")
            else:
                print(
                    f"  Warning: Could not fix {os.path.basename(dylib_path)}: {result.stderr}"
                )
        except FileNotFoundError:
            # vtool not available, try alternative approach
            print(
                f"  Warning: vtool not available, skipping {os.path.basename(dylib_path)}"
            )
        except Exception as e:
            print(f"  Warning: Error fixing {os.path.basename(dylib_path)}: {e}")


def build_with_pyinstaller():
    print("Building with PyInstaller...")
    pyinstaller_executable = get_venv_pyinstaller()
    if os.path.exists(pyinstaller_executable):
        cmd = [pyinstaller_executable, "--clean", "-y", "--dist", "./dist", "build.spec"]
    else:
        python_executable = get_venv_python()
        cmd = [python_executable, "-m", "PyInstaller", "--clean", "-y", "--dist", "./dist", "build.spec"]
    completed_process = subprocess.run(
        cmd,
        text=True,
    )
    if completed_process.returncode != 0:
        print("Error building with PyInstaller.")
        sys.exit(completed_process.returncode)
    print("Build completed.")


# =============================================================================
# Linux AppImage Packaging
# =============================================================================


def download_appimagetool():
    """Download appimagetool if not present."""
    tools_dir = os.path.join(script_dir, "build_tools")
    os.makedirs(tools_dir, exist_ok=True)
    appimagetool_path = os.path.join(tools_dir, "appimagetool")

    if os.path.exists(appimagetool_path):
        print("appimagetool already exists.")
        return appimagetool_path

    print("Downloading appimagetool...")
    try:
        urllib.request.urlretrieve(APPIMAGETOOL_URL, appimagetool_path)
        # Make executable
        st = os.stat(appimagetool_path)
        os.chmod(appimagetool_path, st.st_mode | stat.S_IEXEC)
        print("appimagetool downloaded successfully.")
        return appimagetool_path
    except Exception as e:
        print(f"Error downloading appimagetool: {e}")
        return None


def create_appimage_structure(version):
    """Create the AppDir tree for the AppImage, including launcher metadata.

    The desktop entry is generated by ``linux_packaging.build_desktop_entry``
    so the AppImage and ``.deb`` packages expose identical launcher fields.
    """
    appdir = os.path.join(script_dir, "dist", "AutoSubSync.AppDir")

    # Clean up existing AppDir
    if os.path.exists(appdir):
        shutil.rmtree(appdir)

    os.makedirs(appdir, exist_ok=True)

    # Copy the built application directly to AppDir (flat structure for PyInstaller apps)
    # PyInstaller outputs to dist/AutoSubSync/
    pyinstaller_output = os.path.join(script_dir, "dist", "AutoSubSync")
    if os.path.exists(pyinstaller_output):
        for item in os.listdir(pyinstaller_output):
            src = os.path.join(pyinstaller_output, item)
            dst = os.path.join(appdir, item)
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
    else:
        print(f"ERROR: PyInstaller output not found at {pyinstaller_output}")
        return None

    # Create AppRun script - simple launcher that runs the executable from AppDir
    apprun_content = """#!/bin/bash
# AppRun script for AutoSubSync AppImage
SELF=$(readlink -f "$0")
HERE=${SELF%/*}

# Set library path to find bundled libraries
export LD_LIBRARY_PATH="${HERE}:${LD_LIBRARY_PATH}"

# Execute the main application
exec "${HERE}/AutoSubSync" "$@"
"""
    apprun_path = os.path.join(appdir, "AppRun")
    with open(apprun_path, "w") as f:
        f.write(apprun_content)
    st = os.stat(apprun_path)
    os.chmod(apprun_path, st.st_mode | stat.S_IEXEC)

    # Create .desktop file (required by AppImage specification).
    # The Version field refers to the Desktop Entry Specification (1.0), not
    # the application version, which is recorded in X-AppImage-Version.
    desktop_path = os.path.join(appdir, "AutoSubSync.desktop")
    with open(desktop_path, "w") as f:
        f.write(build_desktop_entry("AutoSubSync", version=version, appimage=True))

    # Copy PNG icon for AppImage (AppImage REQUIRES a PNG icon at the root of AppDir)
    icon_png_src = os.path.join(script_dir, "main", "assets", "icon.png")
    icon_dst = os.path.join(appdir, "autosubsync.png")

    if os.path.exists(icon_png_src):
        shutil.copy2(icon_png_src, icon_dst)
        print("PNG icon copied to AppDir.")

        # Create .DirIcon symlink (used by some file managers for folder icons)
        diricon_path = os.path.join(appdir, ".DirIcon")
        if os.path.exists(diricon_path) or os.path.islink(diricon_path):
            os.remove(diricon_path)
        os.symlink("autosubsync.png", diricon_path)
    else:
        print("ERROR: icon.png not found in main/assets/")
        print("       AppImage will work but won't display an icon.")

    return appdir


def build_appimage():
    """Build AppImage for Linux."""
    with open("main/VERSION", "r") as f:
        version = f.read().strip()

    print("Building AppImage for Linux...")

    # Download appimagetool if needed
    appimagetool = download_appimagetool()
    if not appimagetool:
        print("Error: Could not obtain appimagetool.")
        return None

    # Create AppDir structure
    appdir = create_appimage_structure(version)
    if appdir is None:
        print(
            "Error: Failed to create AppDir structure."
        )
        return None

    # Build the AppImage
    arch, appimagetool_arch = get_arch()

    appimage_name = f"AutoSubSync-linux-{arch}.AppImage"
    appimage_path = os.path.join(script_dir, appimage_name)

    # Remove existing AppImage if present
    if os.path.exists(appimage_path):
        os.remove(appimage_path)

    print(f"Creating AppImage: {appimage_name}")

    # Set ARCH environment variable for appimagetool (requires x86_64/aarch64 format)
    env = os.environ.copy()
    env["ARCH"] = appimagetool_arch

    try:
        completed_process = subprocess.run(
            [appimagetool, "--appimage-extract-and-run", appdir, appimage_path],
            text=True,
            env=env,
            capture_output=True,
        )

        if completed_process.returncode != 0:
            print(f"appimagetool stderr: {completed_process.stderr}")
            print("Error creating AppImage.")
            return None

        print(f"AppImage created successfully: {appimage_name}")
        print(f"Full path: {appimage_path}")

        # Clean up AppDir
        shutil.rmtree(appdir, ignore_errors=True)

        return appimage_path

    except Exception as e:
        print(f"Error running appimagetool: {e}")
        return None


# =============================================================================
# macOS .app Bundle Packaging
# =============================================================================


def sign_macos_app(app_path):
    """Ad-hoc sign the macOS app bundle to prevent Gatekeeper issues."""
    print("Signing macOS application bundle (ad-hoc)...")

    # First, clear any existing quarantine attributes
    try:
        subprocess.run(["xattr", "-cr", app_path], check=False)
        print("Cleared extended attributes.")
    except Exception as e:
        print(f"Warning: Could not clear xattr: {e}")

    # Ad-hoc sign the app bundle with deep signing and force
    # This signs all nested code (frameworks, helpers, etc.)
    try:
        result = subprocess.run(
            ["codesign", "--force", "--deep", "--sign", "-", app_path],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            print("App bundle signed successfully (ad-hoc).")
            return True
        else:
            print(f"Warning: Code signing failed: {result.stderr}")
            return False
    except FileNotFoundError:
        print("Warning: codesign not found. App may trigger Gatekeeper warnings.")
        return False
    except Exception as e:
        print(f"Warning: Code signing error: {e}")
        return False


def package_macos_app():
    """Package macOS .app bundle into a ZIP using ditto to preserve permissions and signatures."""
    with open("main/VERSION", "r") as f:
        version = f.read().strip()

    print("Packaging macOS application bundle...")

    app_path = os.path.join(script_dir, "dist", "AutoSubSync.app")

    if not os.path.exists(app_path):
        print(f"Error: Application bundle not found at {app_path}")
        return None

    # Sign the app bundle before packaging
    sign_macos_app(app_path)

    arch, _ = get_arch()

    # Create a ZIP archive of the .app bundle using ditto
    # ditto preserves macOS-specific attributes, permissions, and code signatures
    zip_name = f"AutoSubSync-macos-{arch}.zip"
    zip_path = os.path.join(script_dir, zip_name)

    # Remove existing zip if present
    if os.path.exists(zip_path):
        os.remove(zip_path)

    print(f"Creating ZIP archive: {zip_name}")

    # Use ditto to create the ZIP - this preserves permissions, symlinks, and signatures
    try:
        result = subprocess.run(
            [
                "ditto",
                "-c",
                "-k",
                "--sequesterRsrc",
                "--keepParent",
                app_path,
                zip_path,
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(f"Error creating ZIP with ditto: {result.stderr}")
            return None
    except FileNotFoundError:
        print("Error: ditto command not found. This should only run on macOS.")
        return None

    print(f"ZIP archive created: {zip_name}")
    print(f"Full path: {zip_path}")

    return zip_path


# =============================================================================
# Windows Packaging
# =============================================================================


def package_windows():
    """Package Windows build into a ZIP archive."""
    print("Packaging Windows application...")

    # The build output is in dist/AutoSubSync/
    dist_dir = os.path.join("dist", "AutoSubSync")
    arch, _ = get_arch()

    zip_name = f"AutoSubSync-windows-{arch}.zip"

    with zipfile.ZipFile(zip_name, "w", zipfile.ZIP_DEFLATED) as zipf:
        for root, _, files in os.walk(dist_dir):
            for file in files:
                file_path = os.path.join(root, file)
                # Files go directly into ZIP root, no subfolder
                arcname = os.path.relpath(file_path, dist_dir)
                zipf.write(file_path, arcname)

    print(f"ZIP archive created: {zip_name}")
    print(f"Full path: {os.path.abspath(zip_name)}")

    return zip_name


# =============================================================================
# Archive Creation (Platform-Specific)
# =============================================================================


def create_archive():
    """Create platform-specific archives, including the Linux .deb package."""
    print("Creating platform-specific package...")

    with open("main/VERSION", "r") as f:
        version = f.read().strip()

    if IS_LINUX:
        # Create the AppImage, tarball, and Debian package for Linux.
        build_appimage()
        create_linux_tarball(version)
        build_deb(script_dir, version, get_arch()[0], output_dir=script_dir)
    elif IS_MACOS:
        # Package .app bundle
        package_macos_app()
    else:
        # Windows
        package_windows()


def create_linux_tarball(version):
    """Create a tar.gz archive for Linux."""
    # The build output is in dist/AutoSubSync/
    dist_dir = os.path.join("dist", "AutoSubSync")
    arch, _ = get_arch()

    tar_name = f"AutoSubSync-linux-{arch}.tar.gz"

    with tarfile.open(tar_name, "w:gz") as tar:
        for root, _, files in os.walk(dist_dir):
            for file in files:
                file_path = os.path.join(root, file)
                # Files go directly into tar root, no subfolder
                arcname = os.path.relpath(file_path, dist_dir)
                tar.add(file_path, arcname=arcname)

    print(f"Tar.gz archive created: {tar_name}")
    print(f"Full path: {os.path.abspath(tar_name)}")


if __name__ == "__main__":
    check_modules()
    create_virtualenv()
    install_requirements()
    remove_webrtcvad_hook()
    ensure_ffmpeg()
    ensure_lapse()
    check_versions()
    fix_macos_dylib_versions()
    build_with_pyinstaller()
    create_archive()
