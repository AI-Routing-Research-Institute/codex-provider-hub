import unittest
from pathlib import Path

from local_proxy_app import APP_VERSION, smoke_test

from scripts.create_local_proxy_smoke_db import create_database


ROOT = Path(__file__).resolve().parents[1]


class MacOSReleaseTests(unittest.TestCase):
    def test_packaged_smoke_test_covers_assets_icon_and_provider_loading(self) -> None:
        # The smoke test itself is platform-neutral; re-asserting it here keeps
        # the macOS release pipeline independently guarded.
        import tempfile

        with tempfile.TemporaryDirectory() as temp_dir:
            database = Path(temp_dir) / "release-smoke.db"
            create_database(database)

            result = smoke_test(database)

        self.assertEqual(result["app_version"], APP_VERSION)
        self.assertEqual(result["provider_count"], 1)
        self.assertTrue(result["current_provider_configured"])
        self.assertEqual(result["credential_count"], 0)
        self.assertEqual(result["service_count"], 1)
        self.assertEqual(result["listen_address"], "127.0.0.1:17890")
        self.assertEqual(
            result["control_paths"],
            ["/control/codex/", "/control/claude/"],
        )
        self.assertEqual(result["control_asset_count"], 5)
        self.assertNotIn("control_ui_modes", result)
        self.assertEqual(result["claude_provider_count"], 1)
        self.assertEqual(result["claude_compatible_provider_count"], 1)
        self.assertTrue(result["tray_backend_available"])
        self.assertTrue(result["claude_transport_available"])
        self.assertTrue(result["client_key_encryption_available"])
        self.assertEqual(result["icon_size"], [64, 64])

    def test_macos_spec_uses_appkit_backend_and_app_bundle(self) -> None:
        spec = (ROOT / "packaging" / "CodexLocalProxy.macos.spec").read_text(
            encoding="utf-8"
        )

        self.assertIn('ROOT / "proxy_static"', spec)
        self.assertIn('ROOT / "proxy_static" / "classic"', spec)
        self.assertIn('ROOT / "proxy_static" / "dist" / "static" / "assets"', spec)
        self.assertIn('control_assets / "classic-features.js"', spec)
        self.assertIn('control_assets / "classic-features.css"', spec)
        self.assertNotIn('ROOT / "proxy_static" / "dist"),', spec)
        self.assertNotIn('ROOT / "local_proxy_static"', spec)
        self.assertNotIn('ROOT / "claude_proxy_static"', spec)
        self.assertIn('collect_submodules("tiktoken_ext")', spec)
        self.assertIn('"_cffi_backend"', spec)
        self.assertIn('"pystray._appkit"', spec)
        self.assertIn("target_arch=\"arm64\"", spec)
        self.assertIn("name=\"CodexLocalProxy-macos-arm64\"", spec)
        self.assertIn("console=False", spec)
        self.assertIn("BUNDLE(", spec)
        self.assertIn("bundle_identifier=", spec)
        self.assertIn("CFBundleShortVersionString", spec)

    def test_macos_build_script_emits_icns_and_zip_artifacts(self) -> None:
        build_script = (
            ROOT / "scripts" / "build_local_proxy_macos.sh"
        ).read_text(encoding="utf-8")

        self.assertIn("--write-icon", build_script)
        self.assertIn(".icns", build_script)
        self.assertIn("CodexLocalProxy.macos.spec", build_script)
        self.assertIn(".zip", build_script)
        self.assertIn("sha256", build_script)


if __name__ == "__main__":
    unittest.main()
