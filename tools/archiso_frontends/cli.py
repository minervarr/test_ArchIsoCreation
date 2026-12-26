"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from archiso_creation import __version__
from archiso_creation.build import build_iso, check_free_space, find_toolchain, toolchain_share
from archiso_creation.checks import doctor, validate_rendered
from archiso_creation.model import Profile
from archiso_creation.profiles import find_profile, list_profiles, load_profile
from archiso_creation.render import render
from archiso_creation.usb import burn, print_usb_disks
from archiso_creation.verify import verify_iso

from . import REPO_ROOT, TOOLS_DIR  # noqa: E402


def _load(name: str, source: str | None) -> Profile:
    return load_profile(find_profile(REPO_ROOT, name), source)


def _build_dir(profile: Profile, value: str | None) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    return REPO_ROOT / "build" / f"{stamp}-{profile.name}"


def cmd_profiles(_: argparse.Namespace) -> int:
    for path in list_profiles(REPO_ROOT):
        profile = load_profile(path)
        print(f"{profile.name:<12} {profile.description}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    profile = _load(args.profile, args.source)
    ok, notes = doctor(REPO_ROOT, profile, args.toolchain)
    for note in notes:
        print(note)
    print()
    print("doctor: " + ("ok" if ok else "FAILED"))
    return 0 if ok else 1


def cmd_render(args: argparse.Namespace) -> int:
    profile = _load(args.profile, args.source)
    build_dir = _build_dir(profile, args.build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    toolchain = find_toolchain(REPO_ROOT, args.toolchain)
    share = toolchain_share(toolchain)
    profile_dir = render(profile, build_dir, share)
    print(f"rendered: {profile_dir}")
    notes, errors = validate_rendered(profile, profile_dir)
    for note in notes:
        print(note)
    for error in errors:
        print(f"FAIL  {error}", file=sys.stderr)
    if errors and not args.force:
        return 1
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    profile = _load(args.profile, args.source)
    build_dir = _build_dir(profile, args.build_dir)
    out_dir = Path(args.out).expanduser().resolve() if args.out else REPO_ROOT / "out"
    build_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    check_free_space(build_dir, out_dir)

    toolchain = find_toolchain(REPO_ROOT, args.toolchain)
    share = toolchain_share(toolchain)
    profile_dir = render(profile, build_dir, share)
    print(f"rendered: {profile_dir}")

    notes, errors = validate_rendered(profile, profile_dir)
    for note in notes:
        print(note)
    for error in errors:
        print(f"FAIL  {error}", file=sys.stderr)
    if errors and not args.force:
        print("aborting before the long build; use --force to ignore", file=sys.stderr)
        return 1

    iso = build_iso(profile, profile_dir, build_dir, out_dir, toolchain)
    print()
    print(f"ISO:      {iso}")
    print(f"SHA256:   {iso.with_suffix(iso.suffix + '.sha256')}")
    print(f"manifest: {iso.with_suffix(iso.suffix + '.json')}")
    print(f"build:    {build_dir}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    iso = Path(args.iso).expanduser().resolve()
    verify_dir = (
        Path(args.dir).expanduser().resolve()
        if args.dir
        else REPO_ROOT / "build" / f"verify-{iso.stem}"
    )
    notes, errors, used_dir = verify_iso(iso, verify_dir, args.toolchain, REPO_ROOT)
    for note in notes:
        print(note)
    for error in errors:
        print(f"FAIL  {error}", file=sys.stderr)
    print()
    print(f"verify: {'ok' if not errors else 'FAILED'} ({used_dir})")
    return 0 if not errors else 1


def cmd_usb_list(_: argparse.Namespace) -> int:
    return print_usb_disks()


def cmd_usb_burn(args: argparse.Namespace) -> int:
    return burn(
        Path(args.iso).expanduser(),
        Path(args.device).expanduser(),
        yes=args.yes,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="iso.py",
        description="Build the Minerva Arch Linux live ISO.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("profiles", help="list profiles")
    p.set_defaults(func=cmd_profiles)

    p = sub.add_parser("doctor", help="check the host and source tree")
    p.add_argument("--profile", default="videos")
    p.add_argument("--source")
    p.add_argument("--toolchain")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("render", help="render the archiso profile only")
    p.add_argument("--profile", default="videos")
    p.add_argument("--source")
    p.add_argument("--build-dir")
    p.add_argument("--toolchain")
    p.add_argument("--force", action="store_true", help="ignore validation errors")
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("build", help="render and build the ISO")
    p.add_argument("--profile", default="videos")
    p.add_argument("--source")
    p.add_argument("--build-dir")
    p.add_argument("--out")
    p.add_argument("--toolchain")
    p.add_argument("--force", action="store_true", help="ignore validation errors")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("verify", help="extract and inspect a built ISO")
    p.add_argument("--iso", required=True)
    p.add_argument("--dir")
    p.add_argument("--toolchain")
    p.set_defaults(func=cmd_verify)

    usb = sub.add_parser("usb", help="list or write USB devices")
    usb_sub = usb.add_subparsers(dest="usb_command", required=True)
    p = usb_sub.add_parser("list", help="list USB disks")
    p.set_defaults(func=cmd_usb_list)
    p = usb_sub.add_parser("burn", help="write an ISO to a USB disk")
    p.add_argument("--iso", required=True)
    p.add_argument("--device", required=True)
    p.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    p.set_defaults(func=cmd_usb_burn)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: {exc}", file=sys.stderr)
        return 1
