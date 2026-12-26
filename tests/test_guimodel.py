from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

# Split layout: the program lives in the sibling repository src_ArchIsoBuilder (env AIC_SRC_DIR).
REPO = Path(os.environ.get("AIC_SRC_DIR") or Path(__file__).resolve().parents[2] / "src_ArchIsoBuilder")
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from archiso_frontends import guimodel

PY = "/usr/bin/python3"
SCRIPT = "/repo/iso.py"


class ArgvTests(unittest.TestCase):
    def test_doctor_minimal(self) -> None:
        self.assertEqual(
            guimodel.doctor_argv(python=PY, script=SCRIPT),
            [PY, SCRIPT, "doctor", "--profile", "videos"],
        )

    def test_doctor_options(self) -> None:
        argv = guimodel.doctor_argv(
            python=PY,
            script=SCRIPT,
            profile="other",
            source="/src",
            toolchain="/tool",
        )
        self.assertEqual(
            argv,
            [
                PY,
                SCRIPT,
                "doctor",
                "--profile",
                "other",
                "--source",
                "/src",
                "--toolchain",
                "/tool",
            ],
        )

    def test_render(self) -> None:
        argv = guimodel.render_argv(
            python=PY,
            script=SCRIPT,
            source="",
            build_dir="/b",
            toolchain=None,
            force=True,
        )
        self.assertEqual(
            argv,
            [
                PY,
                SCRIPT,
                "render",
                "--profile",
                "videos",
                "--build-dir",
                "/b",
                "--force",
            ],
        )

    def test_build(self) -> None:
        argv = guimodel.build_argv(
            python=PY,
            script=SCRIPT,
            build_dir="/b",
            out_dir="/o",
        )
        self.assertEqual(
            argv,
            [
                PY,
                SCRIPT,
                "build",
                "--profile",
                "videos",
                "--build-dir",
                "/b",
                "--out",
                "/o",
            ],
        )

    def test_verify(self) -> None:
        self.assertEqual(
            guimodel.verify_argv(
                python=PY, script=SCRIPT, iso="/out/a.iso", verify_dir="/v"
            ),
            [PY, SCRIPT, "verify", "--iso", "/out/a.iso", "--dir", "/v"],
        )

    def test_usb(self) -> None:
        self.assertEqual(
            guimodel.usb_burn_argv(
                python=PY, script=SCRIPT, iso="/out/a.iso", device="/dev/sda"
            ),
            [
                PY,
                SCRIPT,
                "usb",
                "burn",
                "--iso",
                "/out/a.iso",
                "--device",
                "/dev/sda",
                "--yes",
            ],
        )
        self.assertEqual(
            guimodel.usb_list_argv(python=PY, script=SCRIPT),
            [PY, SCRIPT, "usb", "list"],
        )

    def test_privileges(self) -> None:
        self.assertEqual(
            guimodel.with_privileges(["cmd"], euid=0), ["cmd"]
        )
        self.assertEqual(
            guimodel.with_privileges(
                ["cmd"], euid=1000, pkexec="/usr/bin/pkexec"
            ),
            ["/usr/bin/pkexec", "cmd"],
        )
        self.assertEqual(
            guimodel.with_privileges(["cmd"], euid=1000, pkexec=""), ["cmd"]
        )


class FileTests(unittest.TestCase):
    def test_latest_iso_uses_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "old.iso"
            new = root / "new.iso"
            old.write_bytes(b"old")
            new.write_bytes(b"new")
            (root / "ignored.json").write_text("{}")
            os.utime(old, (1_000, 1_000))
            os.utime(new, (2_000, 2_000))
            self.assertEqual(guimodel.latest_iso(root), new)
            self.assertIsNone(guimodel.latest_iso(root / "missing"))

    def test_usb_rows_walk_children_for_mounts(self) -> None:
        disks = [
            {
                "path": "/dev/sda",
                "size": "29.7G",
                "model": " SanDisk ",
                "serial": "ABC",
                "children": [
                    {"mountpoints": ["/run/media/user/MEDIA"]},
                    {"mountpoints": [None]},
                ],
            }
        ]
        rows = guimodel.usb_rows(disks)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].device, "/dev/sda")
        self.assertEqual(rows[0].model, "SanDisk")
        self.assertEqual(rows[0].mounts, "/run/media/user/MEDIA")
        self.assertIn("/dev/sda", rows[0].label)


class OutputTests(unittest.TestCase):
    def test_parse_build_iso(self) -> None:
        lines = [
            "rendered: /build/x\n",
            "ISO:      /out/minerva-live-2026.10.31-x86_64.iso\n",
            "SHA256:   /out/minerva-live-2026.10.31-x86_64.iso.sha256\n",
        ]
        self.assertEqual(
            guimodel.parse_build_iso(lines),
            Path("/out/minerva-live-2026.10.31-x86_64.iso"),
        )
        self.assertIsNone(guimodel.parse_build_iso(["nothing"]))
        self.assertEqual(
            guimodel.value_after(lines, "rendered:"), "/build/x"
        )

    def test_line_tags(self) -> None:
        self.assertEqual(guimodel.line_tag("$ pacman -S x"), "cmd")
        self.assertEqual(guimodel.line_tag("FAIL  missing tool"), "error")
        self.assertEqual(guimodel.line_tag("error: nope"), "error")
        self.assertEqual(guimodel.line_tag("ok    sway validate lenovo"), "ok")
        self.assertEqual(guimodel.line_tag("warning: careful"), "warn")
        self.assertIsNone(guimodel.line_tag("downloading packages"))

    def test_summaries(self) -> None:
        self.assertEqual(
            guimodel.summarize("doctor", 0), guimodel.Summary("Doctor passed.", True)
        )
        self.assertEqual(guimodel.summarize("doctor", 1).ok, False)
        built = guimodel.summarize(
            "build", 0, ["ISO:      /out/a.iso\n"]
        )
        self.assertEqual(built.text, "Built a.iso.")
        self.assertTrue(built.ok)
        self.assertEqual(guimodel.summarize("build", 2).text, "Build failed (exit 2).")
        self.assertFalse(guimodel.summarize("verify", 1).ok)
        self.assertIsNone(guimodel.summarize("build", 1, cancelled=True).ok)
        self.assertFalse(guimodel.summarize("burn", 1).ok)
        self.assertTrue(guimodel.summarize("burn", 0).ok)


class ProfileTests(unittest.TestCase):
    def test_repository_profiles(self) -> None:
        choices = guimodel.profile_choices(REPO)
        names = [choice.name for choice in choices]
        self.assertIn("videos", names)
        videos = next(choice for choice in choices if choice.name == "videos")
        self.assertEqual(videos.machines, ("lenovo", "acer"))
        self.assertEqual(videos.iso_name, "minerva-live")
        self.assertTrue(videos.description)


if __name__ == "__main__":
    unittest.main()
