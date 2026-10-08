"""Installer protections using temporary bundles; no GUI or real app replacement."""

from pathlib import Path
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts.generate_desktop_icon import generate_icon, ICON_SIZES, write_source_png


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin", "installer uses macOS bundle tools")
class DesktopInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="maximus-installer-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        self.applications = self.root / "Applications"
        self.applications.mkdir()
        self.source = self.root / "dist" / "Maximus.app"
        self.target = self.applications / "Maximus.app"
        self.marker = self.root / "build-ran"
        self.installer = self.scripts / "install_desktop_app.sh"
        shutil.copy2(ROOT / "scripts/install_desktop_app.sh", self.installer)
        self.build_script = self.scripts / "build_desktop_app.sh"
        self.build_script.write_text(
            '#!/bin/bash\nprintf built > "$(dirname "$0")/../build-ran"\n',
            encoding="utf-8",
        )

    def bundle(self, path, identifier="com.maximus.desktop", *, menu_bar=False, icon=True):
        contents = path / "Contents"
        contents.mkdir(parents=True)
        configuration = {"CFBundleIdentifier": identifier, "LSUIElement": menu_bar,
                         "CFBundlePackageType": "APPL", "CFBundleExecutable": "Maximus",
                         "CFBundleIconFile": "AppIcon.icns"}
        with (contents / "Info.plist").open("wb") as handle:
            plistlib.dump(configuration, handle)
        executable = contents / "MacOS" / "Maximus"
        executable.parent.mkdir()
        executable.write_text("#!/bin/bash\nexit 0\n")
        executable.chmod(0o700)
        if icon:
            resources = contents / "Resources"
            resources.mkdir()
            (resources / "AppIcon.icns").write_bytes(b"icns\x00\x00\x00\x10ic07\x00\x00\x00\x08")
        return path

    def run_installer(self, *arguments):
        return subprocess.run(
            ["/bin/bash", str(self.installer), *map(str, arguments)],
            capture_output=True,
            text=True,
            timeout=10,
            env={**os.environ, "MAXIMUS_SILENT": "1", "MAXIMUS_TTS": "0", "MAXIMUS_DUCK": "0"},
        )

    def fake_signature_verifier(self, *, fail_final=False):
        """Exercise installation failures without manufacturing signed test apps."""
        verifier = self.root / "verify-signature"
        verifier.write_text(
            '#!/bin/bash\n'
            + ('case "${!#}" in */Applications/Maximus.app) exit 1 ;; esac\n' if fail_final else "")
            + "exit 0\n",
            encoding="utf-8",
        )
        verifier.chmod(0o700)
        source = self.installer.read_text(encoding="utf-8")
        self.installer.write_text(source.replace("/usr/bin/codesign", f'"{verifier}"'), encoding="utf-8")

    def test_default_rebuilds_current_source_before_validating_output(self):
        result = self.run_installer(self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.marker.read_text(), "built")
        self.assertIn("real built Maximus.app", result.stderr)
        self.assertFalse(self.target.exists())

    def test_skip_build_requires_existing_bundle_and_accepts_both_option_orders(self):
        for arguments in (("--skip-build", self.applications), (self.applications, "--skip-build")):
            with self.subTest(arguments=arguments):
                result = self.run_installer(*arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("real built Maximus.app", result.stderr)
                self.assertFalse(self.marker.exists())

    def test_argument_and_directory_errors_do_not_run_build(self):
        for arguments in (("--unknown",), (self.root / "absent",), (self.applications, self.root)):
            with self.subTest(arguments=arguments):
                result = self.run_installer(*arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.marker.exists())

    def test_unrelated_target_is_rejected_before_build(self):
        self.bundle(self.target, "com.other.application")
        marker = self.target / "keep"
        marker.write_text("unrelated")
        result = self.run_installer(self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unrelated", result.stderr)
        self.assertEqual(marker.read_text(), "unrelated")
        self.assertFalse(self.marker.exists())

    def test_target_symlink_is_rejected_before_build(self):
        unrelated = self.bundle(self.root / "unrelated.app")
        self.target.symlink_to(unrelated, target_is_directory=True)
        result = self.run_installer(self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.target.is_symlink())
        self.assertTrue(unrelated.exists())
        self.assertFalse(self.marker.exists())

    def test_installing_over_source_is_rejected_before_build(self):
        self.bundle(self.source)
        result = self.run_installer(self.source.parent)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside the build output", result.stderr)
        self.assertFalse(self.marker.exists())

    def test_source_symlink_and_outdated_bundle_are_rejected(self):
        real_source = self.bundle(self.root / "old.app", menu_bar=True)
        self.source.parent.mkdir()
        self.source.symlink_to(real_source, target_is_directory=True)
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("real built", result.stderr)
        self.source.unlink()
        shutil.copytree(real_source, self.source)
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("updated native-controls app", result.stderr)

    def test_iconless_bundle_is_rejected_before_replacement(self):
        self.bundle(self.source, icon=False)
        self.bundle(self.target)
        retained = self.target / "retained"
        retained.write_text("old client")
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("native AppIcon.icns", result.stderr)
        self.assertEqual(retained.read_text(), "old client")
        self.assertEqual(list(self.applications.glob(".maximus-install.*")), [])

    def test_broken_entry_point_is_rejected_before_replacement(self):
        self.bundle(self.source)
        (self.source / "Contents/MacOS/Maximus").unlink()
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("native application entry point", result.stderr)
        self.assertFalse(self.target.exists())

    def test_icon_symlink_and_bad_header_are_rejected(self):
        self.bundle(self.source)
        icon = self.source / "Contents/Resources/AppIcon.icns"
        icon.write_bytes(b"not a native icon")
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("native AppIcon.icns", result.stderr)
        icon.unlink()
        elsewhere = self.root / "icon.icns"
        elsewhere.write_bytes(b"icns\x00\x00\x00\x10ic07\x00\x00\x00\x08")
        icon.symlink_to(elsewhere)
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.target.exists())

    def test_failed_build_leaves_existing_native_app_untouched(self):
        self.bundle(self.target)
        retained = self.target / "retained"
        retained.write_text("old client")
        self.build_script.write_text("#!/bin/bash\nexit 37\n")
        result = self.run_installer(self.applications)
        self.assertEqual(result.returncode, 37)
        self.assertEqual(retained.read_text(), "old client")
        self.assertEqual(list(self.applications.glob(".maximus-install.*")), [])

    def test_final_signature_failure_restores_previous_bundle(self):
        self.bundle(self.source)
        (self.source / "new-client").write_text("new")
        self.bundle(self.target)
        (self.target / "old-client").write_text("old")
        self.fake_signature_verifier(fail_final=True)
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.target / "old-client").exists())
        self.assertFalse((self.target / "new-client").exists())
        self.assertEqual(list(self.applications.glob(".maximus-install.*")), [])

    def test_verified_staged_install_replaces_bundle_and_cleans_staging(self):
        self.bundle(self.source)
        (self.source / "new-client").write_text("new")
        self.bundle(self.target)
        (self.target / "old-client").write_text("old")
        self.fake_signature_verifier()
        result = self.run_installer(self.applications, "--skip-build")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.target / "new-client").exists())
        self.assertFalse((self.target / "old-client").exists())
        self.assertFalse(self.marker.exists())
        self.assertEqual(list(self.applications.glob(".maximus-install.*")), [])


class NativeIconTests(unittest.TestCase):
    def test_source_is_a_1024_pixel_rgba_png(self):
        import struct
        import zlib
        with tempfile.TemporaryDirectory(prefix="maximus-icon-test-") as temporary:
            icon = Path(temporary) / "source.png"
            write_source_png(icon)
            content = icon.read_bytes()
            self.assertEqual(content[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">IIBBBBB", content[16:29]),
                             (1024, 1024, 8, 6, 0, 0, 0))
            length = struct.unpack(">I", content[33:37])[0]
            rows = zlib.decompress(content[41:41 + length])
            self.assertEqual(len(rows), 1024 * (1 + 1024 * 4))
            self.assertEqual(rows[4], 0)  # Transparent rounded corner.
            glyph = 400 * (1 + 1024 * 4) + 1 + 300 * 4
            self.assertEqual(rows[glyph:glyph + 4], bytes((238, 240, 228, 255)))

    def test_sips_generates_all_sizes_then_iconutil_compiles_before_replace(self):
        import struct
        calls = []
        def fake_run(arguments, **options):
            calls.append((arguments, options))
            if arguments[0] == "/usr/bin/sips":
                Path(arguments[-1]).write_bytes(b"resized png")
            else:
                Path(arguments[-1]).write_bytes(b"icns" + struct.pack(">I", 16) + b"ic07\x00\x00\x00\x08")
            return subprocess.CompletedProcess(arguments, 0)
        with tempfile.TemporaryDirectory(prefix="maximus-icon-test-") as temporary:
            output = Path(temporary) / "AppIcon.icns"
            with mock.patch("scripts.generate_desktop_icon.subprocess.run", side_effect=fake_run):
                generate_icon(output)
            self.assertTrue(output.read_bytes().startswith(b"icns"))
            self.assertEqual(list(Path(temporary).iterdir()), [output])
        self.assertEqual(len(calls), 11)
        for ((size, scale), (arguments, options)) in zip(ICON_SIZES, calls):
            suffix = "@2x" if scale == 2 else ""
            self.assertEqual(arguments[:4], ["/usr/bin/sips", "-z", str(size * scale), str(size * scale)])
            self.assertEqual(Path(arguments[-1]).name, f"icon_{size}x{size}{suffix}.png")
            self.assertTrue(options["check"])
            self.assertEqual(options["stdout"], subprocess.DEVNULL)
        self.assertEqual(calls[-1][0][:3], ["/usr/bin/iconutil", "-c", "icns"])

    def test_bad_iconutil_output_preserves_previous_icon_and_cleans_temporary_files(self):
        def fake_run(arguments, **options):
            Path(arguments[-1]).write_bytes(b"not an icon")
            return subprocess.CompletedProcess(arguments, 0)
        with tempfile.TemporaryDirectory(prefix="maximus-icon-test-") as temporary:
            output = Path(temporary) / "AppIcon.icns"
            output.write_bytes(b"previous icon")
            with mock.patch("scripts.generate_desktop_icon.subprocess.run", side_effect=fake_run):
                with self.assertRaisesRegex(RuntimeError, "valid native application icon"):
                    generate_icon(output)
            self.assertEqual(output.read_bytes(), b"previous icon")
            self.assertEqual(list(Path(temporary).iterdir()), [output])

    def test_build_declares_native_icon_and_normal_dock_metadata_before_signing(self):
        source = (ROOT / "scripts/build_desktop_app.sh").read_text()
        self.assertIn('--icon "${ICON_PATH}"', source)
        self.assertIn('"CFBundleIconFile": "AppIcon.icns"', source)
        self.assertIn('"LSUIElement": False', source)
        self.assertNotIn("rumps", source)
        self.assertLess(source.index("generate_desktop_icon.py"), source.index('"${BUILD_PYTHON}" -m PyInstaller.utils'))
        self.assertLess(source.index('"CFBundleIconFile"'), source.index('"${BUILD_PYTHON}" -m PyInstaller \\\n'))


if __name__ == "__main__":
    unittest.main()
