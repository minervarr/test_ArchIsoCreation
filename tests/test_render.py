from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Split layout: the program lives in the sibling repository src_ArchIsoBuilder (env AIC_SRC_DIR).
REPO = Path(os.environ.get("AIC_SRC_DIR") or Path(__file__).resolve().parents[2] / "src_ArchIsoBuilder")
sys.path.insert(0, str(REPO / "src"))

from archiso_creation.build import find_toolchain, toolchain_share
from archiso_creation.profiles import find_profile, load_profile
from archiso_creation.render import SOURCE_FILES, render, snapshot_source
from archiso_creation.util import strip_jsonc

class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profile = load_profile(find_profile(REPO, "videos"))

    def test_machines(self) -> None:
        self.assertEqual([m.name for m in self.profile.machines], ["lenovo", "acer"])
        self.assertIn("minerva.machine=lenovo", self.profile.machines[0].kernel_params)
        self.assertIn("minerva.machine=acer", self.profile.machines[1].kernel_params)

    def test_required_packages(self) -> None:
        packages = set(self.profile.packages)
        for name in ("firefox", "fcitx5-im", "mpv", "sway", "linux-firmware"):
            self.assertIn(name, packages)
        machine_packages = {m.name: set(m.packages) for m in self.profile.machines}
        self.assertIn("vulkan-radeon", machine_packages["lenovo"])
        self.assertIn("vulkan-intel", machine_packages["acer"])
        self.assertIn("vulkan-nouveau", machine_packages["acer"])

    def test_source_allowlist(self) -> None:
        for rel in SOURCE_FILES:
            if "{machine}" in rel:
                for machine in self.profile.machines:
                    self.assertTrue(
                        (self.profile.source_dir / rel.format(machine=machine.name)).is_file()
                    )
            else:
                self.assertTrue((self.profile.source_dir / rel).is_file())


class JsoncTests(unittest.TestCase):
    def test_comments_stripped_strings_kept(self) -> None:
        text = '{\n  // line\n  "a": "http://x // y", /* block */\n  "b": 1\n}'
        self.assertEqual(json.loads(strip_jsonc(text)), {"a": "http://x // y", "b": 1})


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.profile = load_profile(find_profile(REPO, "videos"))
        cls.toolchain = find_toolchain(REPO, os.environ.get("AIC_TOOLCHAIN") or None)
        cls.share = toolchain_share(cls.toolchain)

    def test_snapshot_does_not_copy_streamer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snap = snapshot_source(self.profile, root)
            self.assertFalse((snap / "streamer").exists())
            self.assertFalse((snap / ".git").exists())
            self.assertTrue((snap / "sway/generated/lenovo.conf").is_file())
            self.assertTrue((snap / "sway/generated/acer.conf").is_file())
            manifest = json.loads((snap / "MANIFEST.json").read_text())
            self.assertIn("git", manifest)
            self.assertIn("files", manifest)

    def test_render_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile_dir = render(self.profile, root, self.share)
            self.assertTrue((profile_dir / "efiboot/loader/entries/10-lenovo.conf").is_file())
            self.assertTrue((profile_dir / "efiboot/loader/entries/20-acer.conf").is_file())
            self.assertTrue((profile_dir / "airootfs/usr/bin/badged").is_file())
            self.assertTrue((profile_dir / "airootfs/etc/minerva/sway/lenovo.conf").is_file())
            self.assertTrue((profile_dir / "airootfs/etc/minerva/sway/acer.conf").is_file())
            self.assertTrue((profile_dir / "airootfs/etc/shadow").read_text().startswith("root:!"))

            loader = (profile_dir / "efiboot/loader/loader.conf").read_text()
            self.assertIn("timeout 30", loader)
            entry = (profile_dir / "efiboot/loader/entries/10-lenovo.conf").read_text()
            self.assertIn("minerva.machine=lenovo", entry)
            self.assertIn("cow_spacesize=4G", entry)

            sway = (profile_dir / "airootfs/etc/minerva/sway/acer.conf").read_text()
            self.assertNotIn("exec swayidle", sway)
            self.assertIn("output eDP-1 disable", sway)

            waybar = (
                profile_dir / "airootfs/etc/skel/.config/waybar/config.jsonc"
            ).read_text()
            self.assertNotIn("pwvucontrol", waybar)
            self.assertIn("pavucontrol", waybar)

    def test_validate_rendered_accepts_jsonc_waybar(self) -> None:
        from archiso_creation.checks import validate_rendered

        with tempfile.TemporaryDirectory() as tmp:
            profile_dir = render(self.profile, Path(tmp), self.share)
            _notes, errors = validate_rendered(self.profile, profile_dir)
            self.assertFalse([e for e in errors if "waybar" in e], errors)

    def test_profiledef(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            profile_dir = render(self.profile, Path(tmp), self.share)
            text = (profile_dir / "profiledef.sh").read_text()
            self.assertIn("bootmodes=('uefi.systemd-boot')", text)
            self.assertIn('airootfs_image_type="squashfs"', text)
            self.assertIn("/etc/sudoers.d/10-live", text)
            self.assertIn("/usr/bin/badged", text)


if __name__ == "__main__":
    unittest.main()
