"""The packaging script and the installer, as far as they can be checked without building."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from app import __version__
from app.core.constants import APP_MUTEX
from app.database.engine import MIGRATIONS_DIR
from app.ui.theme_manager import ICON_PATH, STYLES_DIR
from scripts import build_windows as build


def installer_lines() -> list[str]:
    text = build.INSTALLER_SCRIPT.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if line.strip() and not line.startswith(";")]


def _fake_build(folder: Path) -> Path:
    for source, target in build.DATA_FILES:
        for path in build.ROOT.glob(source):
            if path.is_file():
                copy = folder / build.CONTENTS / target / path.name
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_bytes(path.read_bytes())
    return folder


def test_every_file_read_at_run_time_is_packed() -> None:
    packed = {path for source, _ in build.DATA_FILES for path in build.ROOT.glob(source)}
    needed = {ICON_PATH, *STYLES_DIR.glob("*.qss"), *STYLES_DIR.glob("*.svg")}
    needed |= {MIGRATIONS_DIR / "env.py", *(MIGRATIONS_DIR / "versions").glob("2*.py")}
    assert needed <= packed
    for source, target in build.DATA_FILES:
        assert Path(source).parent.as_posix() == target  # The code finds them beside itself.
        assert list(build.ROOT.glob(source)), source


def test_pyinstaller_arguments(tmp_path: Path) -> None:
    arguments = build.pyinstaller_arguments(tmp_path / "version.txt")
    assert arguments[0].endswith("main.py")
    assert {"--windowed", "--onedir", "--name=PersonalPulse"} <= set(arguments)
    assert f"--version-file={tmp_path / 'version.txt'}" in arguments
    assert sum(a.startswith("--add-data=") for a in arguments) == len(build.DATA_FILES)
    assert not any(a.startswith("--version-file") for a in build.pyinstaller_arguments(None))


def test_version_resource_is_valid() -> None:
    seen: dict[str, object] = {}

    def record(name: str) -> object:
        def made(*args: object, **kwargs: object) -> tuple[object, ...]:
            seen[name] = kwargs or args
            return (name, *args)

        return made

    names = (
        "VSVersionInfo FixedFileInfo StringFileInfo StringTable StringStruct VarFileInfo VarStruct"
    )
    eval(build.version_resource("2.5"), {name: record(name) for name in names.split()})
    fixed = seen["FixedFileInfo"]
    assert isinstance(fixed, dict)
    assert fixed["filevers"] == (2, 5, 0, 0)


def test_contents_are_checked(tmp_path: Path) -> None:
    folder = _fake_build(tmp_path / "PersonalPulse")
    assert build.check_contents(folder) > 0
    private = folder / "personal_tracker.db"
    private.write_bytes(b"x")
    with pytest.raises(build.BuildError, match="private files"):
        build.check_contents(folder)
    private.unlink()
    (folder / build.CONTENTS / "app/ui/styles/dark.qss").unlink()
    with pytest.raises(build.BuildError, match=r"lacks app/ui/styles/dark\.qss"):
        build.check_contents(folder)


@pytest.mark.parametrize(
    ("code", "result", "problem"),
    [
        (0, {"ok": True, "frozen": True, "version": __version__, "passed": ["a"]}, None),
        (1, {"ok": False, "error": "No font"}, "No font"),
        (0, {"ok": True, "frozen": False, "version": __version__}, "another program"),
        (0, {"ok": True, "frozen": True, "version": "0.0.1"}, "another program"),
        (3, None, "ended with 3 and no result"),
    ],
    ids=["good", "failed", "not packaged", "old build", "crashed"],
)
def test_self_test_result_is_read(
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    result: dict[str, object] | None,
    problem: str | None,
) -> None:
    def run(command: list[str], **options: object) -> object:
        environment = options["env"]
        assert isinstance(environment, dict)
        assert "PERSONALPULSE_DATA_DIR" not in environment
        folder = Path(command[2])
        if result is not None:
            folder.mkdir()
            (folder / "self_test.json").write_text(json.dumps(result), encoding="utf-8")
        return build.subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(build.subprocess, "run", run)
    if problem is None:
        assert build.self_test(Path("program")) == ["a"]
    else:
        with pytest.raises(build.BuildError, match=problem):
            build.self_test(Path("program"))


def test_a_build_elsewhere_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert build.main([]) == 1
    assert build.main(["--any-system", "--installer"]) == 1
    assert "Run this on Windows" in capsys.readouterr().err


def test_installer_goes_to_program_files_and_never_touches_the_data() -> None:
    lines = installer_lines()
    assert r"DefaultDirName={autopf}\{#AppName}" in lines
    assert "PrivilegesRequired=admin" in lines
    code = "\n".join(line for line in lines if not line.startswith("ConfirmUninstall"))
    assert "appdata" not in code.casefold()
    assert "[UninstallDelete]" not in lines
    deletes = lines[lines.index("[InstallDelete]") + 1]
    assert deletes == rf'Type: filesandordirs; Name: "{{app}}\{build.CONTENTS}"'


def test_installer_uses_what_the_script_passes() -> None:
    text = "\n".join(installer_lines())
    passed = {m[1] for a in build.installer_arguments() if (m := re.match(r"/D(\w+)=", a))}
    assert passed == set(re.findall(r"#ifndef (\w+)", text))
    for name in passed:
        assert f"{{#{name}}}" in text, name
    assert f'#define AppMutex "{APP_MUTEX}"' in text
