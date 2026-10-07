"""Installer protections using temporary bundles; no GUI or real app replacement."""

from pathlib import Path
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest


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

    def bundle(self, path, identifier="com.maximus.desktop", *, menu_bar=True):
        contents = path / "Contents"
        contents.mkdir(parents=True)
        with (contents / "Info.plist").open("wb") as handle:
            plistlib.dump({"CFBundleIdentifier": identifier, "LSUIElement": menu_bar}, handle)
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
        real_source = self.bundle(self.root / "old.app", menu_bar=False)
        self.source.parent.mkdir()
        self.source.symlink_to(real_source, target_is_directory=True)
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("real built", result.stderr)
        self.source.unlink()
        shutil.copytree(real_source, self.source)
        result = self.run_installer("--skip-build", self.applications)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("updated menu-bar app", result.stderr)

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


if __name__ == "__main__":
    unittest.main()
