"""Builds the Windows program with PyInstaller, tests it, and makes the installer.

    python scripts/build_windows.py                # program and self-test
    python scripts/build_windows.py --installer    # also the installer, with Inno Setup 6

Run it on Windows, because PyInstaller packs for the system it runs on. The program ends up in
``dist/PersonalPulse`` and the installer in ``dist/installer``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import __version__  # noqa: E402
from app.core.constants import APP_MUTEX, APP_NAME  # noqa: E402

DIST_DIR = ROOT / "dist"
WORK_DIR = ROOT / "build"
PROGRAM_DIR = DIST_DIR / APP_NAME
INSTALLER_DIR = DIST_DIR / "installer"
INSTALLER_SCRIPT = ROOT / "installer" / "personal_pulse.iss"
ICON = ROOT / "app" / "ui" / "assets" / "personal_pulse.ico"
# Where PyInstaller puts everything but the program itself.
CONTENTS = "_internal"

# Files read while the app runs, each kept in the folder where the code looks for it. Alembic
# needs the migrations as source files, not only as compiled modules.
DATA_FILES = (
    ("app/ui/styles/*.qss", "app/ui/styles"),
    ("app/ui/styles/*.svg", "app/ui/styles"),
    ("app/ui/assets/*", "app/ui/assets"),
    ("app/database/migrations/*.py", "app/database/migrations"),
    ("app/database/migrations/versions/*.py", "app/database/migrations/versions"),
)
# Used only by the migration files, which PyInstaller does not read.
HIDDEN_IMPORTS = ("logging.config",)
# Optional extras of the libraries that the app never uses.
EXCLUDED = ("pandas", "tkinter", "pytest", "IPython")
# Names that belong to a user and must never be in a build.
_PRIVATE = re.compile(r"\.(db|db-wal|db-shm|sqlite3|log|xlsx)$|^(context|CLAUDE_PROMPT)\.md$")
SELF_TEST_TIMEOUT = 300


class BuildError(Exception):
    """The build cannot go on. The message says why."""


def pyinstaller_arguments(version_file: Path | None) -> list[str]:
    arguments = [
        str(ROOT / "app" / "main.py"),
        f"--name={APP_NAME}",
        "--onedir",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--log-level=WARN",
        f"--contents-directory={CONTENTS}",
        f"--icon={ICON}",
        f"--paths={ROOT}",
        f"--distpath={DIST_DIR}",
        f"--workpath={WORK_DIR}",
        f"--specpath={WORK_DIR}",
    ]
    arguments += [f"--add-data={ROOT / source}:{target}" for source, target in DATA_FILES]
    arguments += [f"--hidden-import={name}" for name in HIDDEN_IMPORTS]
    arguments += [f"--exclude-module={name}" for name in EXCLUDED]
    if version_file is not None:
        arguments.append(f"--version-file={version_file}")
    return arguments


def version_resource(version: str) -> str:
    """What Windows shows under Properties > Details."""
    numbers = tuple(int(part) for part in version.split("."))
    numbers += (0,) * (4 - len(numbers))
    texts = {
        "FileDescription": APP_NAME,
        "FileVersion": version,
        "InternalName": APP_NAME,
        "OriginalFilename": f"{APP_NAME}.exe",
        "ProductName": APP_NAME,
        "ProductVersion": version,
    }
    strings = ", ".join(f"StringStruct({key!r}, {text!r})" for key, text in texts.items())
    return (
        "VSVersionInfo(\n"
        f"  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3F, flags=0x0,\n"
        "    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n"
        f"  kids=[StringFileInfo([StringTable('040904B0', [{strings}])]),\n"
        "    VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n"
    )


def program_path(folder: Path = PROGRAM_DIR) -> Path:
    return folder / (f"{APP_NAME}.exe" if sys.platform == "win32" else APP_NAME)


def build_program() -> None:
    try:
        import PyInstaller.__main__ as pyinstaller
    except ImportError as exc:
        raise BuildError("PyInstaller is missing. Run: pip install -r requirements.txt") from exc
    WORK_DIR.mkdir(exist_ok=True)
    version_file = None
    if sys.platform == "win32":
        version_file = WORK_DIR / "version_info.txt"
        version_file.write_text(version_resource(__version__), encoding="utf-8")
    pyinstaller.run(pyinstaller_arguments(version_file))


def check_contents(folder: Path) -> int:
    """Require every data file, and nothing private. Returns the size in bytes."""
    missing = [
        f"{target}/{path.name}"
        for source, target in DATA_FILES
        for path in ROOT.glob(source)
        if path.is_file() and not (folder / CONTENTS / target / path.name).is_file()
    ]
    if missing:
        raise BuildError(f"The build lacks {', '.join(missing)}")
    files = [p for p in folder.rglob("*") if p.is_file() and not p.is_symlink()]
    private = [str(path) for path in files if _PRIVATE.search(path.name)]
    if private:
        raise BuildError(f"The build holds private files: {', '.join(private)}")
    return sum(path.stat().st_size for path in files)


def self_test(program: Path) -> list[str]:
    """Run the packaged program in an empty folder. Returns the checks that it passed."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary) / "self-test"
        # Nothing of this Python or of the user's settings may reach the program.
        environment = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("PYTHON", "PERSONALPULSE_"))
        }
        try:
            finished = subprocess.run(
                [str(program), "--self-test", str(folder)],
                cwd=temporary,
                env=environment,
                timeout=SELF_TEST_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BuildError(f"The packaged program did not run: {exc}") from exc
        report = folder / "self_test.json"
        if not report.is_file():
            raise BuildError(f"The packaged program ended with {finished.returncode} and no result")
        result = json.loads(report.read_text(encoding="utf-8"))
    if finished.returncode or not result["ok"]:
        raise BuildError(f"The self-test failed:\n{result['error']}")
    if not result["frozen"] or result["version"] != __version__:
        raise BuildError(f"The self-test ran another program: {result}")
    return result["passed"]


def find_inno_setup() -> Path:
    found = shutil.which("ISCC")
    if found:
        return Path(found)
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(variable)
        if base:
            folder = Path(base) / "Programs" if variable == "LOCALAPPDATA" else Path(base)
            for path in sorted(folder.glob("Inno Setup */ISCC.exe"), reverse=True):
                return path
    raise BuildError("Inno Setup 6 is missing. Get it from https://jrsoftware.org/isdl.php")


def installer_arguments() -> list[str]:
    return [
        f"/DAppName={APP_NAME}",
        f"/DAppVersion={__version__}",
        f"/DAppMutex={APP_MUTEX}",
        f"/DProgramDir={PROGRAM_DIR}",
        f"/DIconFile={ICON}",
        f"/O{INSTALLER_DIR}",
        "/Qp",
        str(INSTALLER_SCRIPT),
    ]


def build_installer() -> Path:
    compiler = find_inno_setup()
    finished = subprocess.run([str(compiler), *installer_arguments()], check=False)
    path = INSTALLER_DIR / f"{APP_NAME}-{__version__}-setup.exe"
    if finished.returncode or not path.is_file():
        raise BuildError(f"Inno Setup failed with {finished.returncode}")
    return path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build PersonalPulse for Windows.")
    parser.add_argument("--installer", action="store_true", help="also make the installer")
    parser.add_argument("--skip-self-test", action="store_true", help="do not run the result")
    parser.add_argument(
        "--any-system",
        action="store_true",
        help="build for the system in use, to try the script out where there is no Windows",
    )
    options = parser.parse_args(argv)
    try:
        if sys.platform != "win32" and (options.installer or not options.any_system):
            raise BuildError("Run this on Windows. PyInstaller cannot build for another system.")
        build_program()
        size = check_contents(PROGRAM_DIR)
        print(f"Built {program_path()} ({size / 1_000_000:.0f} MB with its files)")
        if not options.skip_self_test:
            passed = self_test(program_path())
            print(f"Self-test passed: {', '.join(passed)}")
        if options.installer:
            installer = build_installer()
            print(f"Built {installer} ({installer.stat().st_size / 1_000_000:.0f} MB)")
    except BuildError as exc:
        print(f"Build failed. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
