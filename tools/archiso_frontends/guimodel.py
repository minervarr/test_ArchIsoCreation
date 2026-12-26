"""Command and formatting helpers for the GTK front end.

This module deliberately has no ``gi`` import so the logic can be tested on a
headless machine.  Everything here is either a pure transformation or reads
the repository's existing TOML profiles.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from . import REPO_ROOT, TOOLS_DIR  # noqa: E402
from archiso_creation.profiles import list_profiles, load_profile


ENTRY_SCRIPT = TOOLS_DIR / "iso.py"
DEFAULT_PROFILE = "videos"


class ProfileChoice(NamedTuple):
    name: str
    description: str
    machines: tuple[str, ...]
    iso_name: str


class UsbRow(NamedTuple):
    device: str
    size: str
    model: str
    mounts: str
    serial: str

    @property
    def label(self) -> str:
        mounts = self.mounts or "not mounted"
        return f"{self.device}  {self.size}  {self.model}  ({mounts})"


class Summary(NamedTuple):
    text: str
    ok: bool | None


def _opt(flag: str, value: object | None) -> list[str]:
    if value is None:
        return []
    text = str(value).strip()
    return [flag, text] if text else []


def doctor_argv(
    *,
    python: str = sys.executable,
    script: str | Path = ENTRY_SCRIPT,
    profile: str = DEFAULT_PROFILE,
    source: str | Path | None = None,
    toolchain: str | Path | None = None,
) -> list[str]:
    argv = [str(python), str(script), "doctor", "--profile", profile]
    argv += _opt("--source", source)
    argv += _opt("--toolchain", toolchain)
    return argv


def render_argv(
    *,
    python: str = sys.executable,
    script: str | Path = ENTRY_SCRIPT,
    profile: str = DEFAULT_PROFILE,
    source: str | Path | None = None,
    build_dir: str | Path | None = None,
    toolchain: str | Path | None = None,
    force: bool = False,
) -> list[str]:
    argv = [str(python), str(script), "render", "--profile", profile]
    argv += _opt("--source", source)
    argv += _opt("--build-dir", build_dir)
    argv += _opt("--toolchain", toolchain)
    if force:
        argv.append("--force")
    return argv


def build_argv(
    *,
    python: str = sys.executable,
    script: str | Path = ENTRY_SCRIPT,
    profile: str = DEFAULT_PROFILE,
    source: str | Path | None = None,
    build_dir: str | Path | None = None,
    out_dir: str | Path | None = None,
    toolchain: str | Path | None = None,
    force: bool = False,
) -> list[str]:
    argv = [str(python), str(script), "build", "--profile", profile]
    argv += _opt("--source", source)
    argv += _opt("--build-dir", build_dir)
    argv += _opt("--out", out_dir)
    argv += _opt("--toolchain", toolchain)
    if force:
        argv.append("--force")
    return argv


def verify_argv(
    *,
    python: str = sys.executable,
    script: str | Path = ENTRY_SCRIPT,
    iso: str | Path,
    verify_dir: str | Path | None = None,
    toolchain: str | Path | None = None,
) -> list[str]:
    argv = [str(python), str(script), "verify", "--iso", str(iso)]
    argv += _opt("--dir", verify_dir)
    argv += _opt("--toolchain", toolchain)
    return argv


def usb_list_argv(
    *,
    python: str = sys.executable,
    script: str | Path = ENTRY_SCRIPT,
) -> list[str]:
    return [str(python), str(script), "usb", "list"]


def usb_burn_argv(
    *,
    python: str = sys.executable,
    script: str | Path = ENTRY_SCRIPT,
    iso: str | Path,
    device: str | Path,
    yes: bool = True,
) -> list[str]:
    argv = [
        str(python),
        str(script),
        "usb",
        "burn",
        "--iso",
        str(iso),
        "--device",
        str(device),
    ]
    if yes:
        argv.append("--yes")
    return argv


def with_privileges(
    argv: Sequence[str],
    *,
    euid: int | None = None,
    pkexec: str | None = None,
) -> list[str]:
    """Wrap a command in pkexec when the current user is not root.

    ``pkexec=""`` disables the wrapper (used by tests to stand in for a host
    without polkit).
    """
    effective_uid = os.geteuid() if euid is None else euid
    if effective_uid == 0:
        return list(argv)
    helper = shutil.which("pkexec") if pkexec is None else pkexec
    if helper:
        return [helper, *argv]
    return list(argv)


def latest_iso(out_dir: str | Path) -> Path | None:
    directory = Path(out_dir)
    try:
        candidates = [path for path in directory.glob("*.iso") if path.is_file()]
    except OSError:
        return None
    if not candidates:
        return None
    try:
        return max(candidates, key=lambda path: path.stat().st_mtime)
    except OSError:
        return candidates[-1]


def profile_choices(repo_root: str | Path = REPO_ROOT) -> list[ProfileChoice]:
    choices: list[ProfileChoice] = []
    for path in list_profiles(Path(repo_root)):
        profile = load_profile(path)
        choices.append(
            ProfileChoice(
                name=profile.name,
                description=profile.description,
                machines=tuple(machine.name for machine in profile.machines),
                iso_name=profile.iso_name,
            )
        )
    return choices


def _walk_devices(devices: Iterable[Mapping[str, object]]) -> Iterable[Mapping[str, object]]:
    for device in devices:
        yield device
        children = device.get("children")
        if isinstance(children, list):
            yield from _walk_devices(
                child for child in children if isinstance(child, Mapping)
            )


def _mountpoints(device: Mapping[str, object]) -> list[str]:
    points: list[str] = []
    for item in _walk_devices([device]):
        mounts = item.get("mountpoints")
        if isinstance(mounts, list):
            points.extend(str(point) for point in mounts if point)
    return points


def usb_rows(disks: Iterable[Mapping[str, object]]) -> list[UsbRow]:
    rows: list[UsbRow] = []
    for disk in disks:
        rows.append(
            UsbRow(
                device=str(disk.get("path") or disk.get("name") or ""),
                size=str(disk.get("size") or "?"),
                model=str(disk.get("model") or "").strip(),
                mounts=", ".join(_mountpoints(disk)),
                serial=str(disk.get("serial") or "").strip(),
            )
        )
    return rows


def value_after(lines: Sequence[str], prefix: str) -> str | None:
    for line in reversed(lines):
        text = line.strip()
        if text.startswith(prefix):
            value = text[len(prefix) :].strip()
            if value:
                return value
    return None


def parse_build_iso(lines: Sequence[str]) -> Path | None:
    value = value_after(lines, "ISO:")
    return Path(value) if value else None


def line_tag(line: str) -> str | None:
    """Pick a TextBuffer tag for one CLI output line."""
    text = line.strip()
    if text.startswith("$ "):
        return "cmd"
    if text.startswith(("FAIL", "error:", "Error:", "ERROR")):
        return "error"
    if text.startswith(("ok ", "ok\t", "done:")):
        return "ok"
    if text.startswith(("warning:", "Warning:", "WARNING", "skip ")):
        return "warn"
    return None


def summarize(
    action: str,
    returncode: int,
    lines: Sequence[str] = (),
    *,
    cancelled: bool = False,
) -> Summary:
    if cancelled:
        return Summary("Cancelled.", None)
    if action == "doctor":
        if returncode == 0:
            return Summary("Doctor passed.", True)
        return Summary("Doctor reported problems.", False)
    if action == "render":
        if returncode == 0:
            return Summary("Render complete.", True)
        return Summary(f"Render failed (exit {returncode}).", False)
    if action == "build":
        if returncode == 0:
            iso = parse_build_iso(lines)
            return Summary(
                f"Built {iso.name}." if iso else "Build finished; no ISO reported.",
                True,
            )
        return Summary(f"Build failed (exit {returncode}).", False)
    if action == "verify":
        if returncode == 0:
            return Summary("Verification passed.", True)
        return Summary("Verification failed.", False)
    if action == "burn":
        if returncode == 0:
            return Summary("USB write complete.", True)
        return Summary(f"USB write failed (exit {returncode}).", False)
    if action == "usb-list":
        return Summary("USB devices refreshed.", True if returncode == 0 else False)
    return Summary(
        "Command finished." if returncode == 0 else f"Command failed (exit {returncode}).",
        returncode == 0,
    )
