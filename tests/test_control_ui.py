import tempfile
import unittest
from pathlib import Path

from local_proxy.control_ui import CONTROL_INDEX, resolve_control_asset


class ControlUiTests(unittest.TestCase):
    def test_only_classic_page_assets_are_served_even_after_an_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self.assertEqual(CONTROL_INDEX, "classic/index.html")
            for name, relative_path in {
                "hub.svg": "classic/hub.svg",
                "app.js": "classic/app.js",
                "styles.css": "classic/styles.css",
                "assets/classic-features.js": "dist/static/assets/classic-features.js",
                "assets/classic-features.css": "dist/static/assets/classic-features.css",
            }.items():
                with self.subTest(name=name):
                    self.assertIsNone(resolve_control_asset(root, name))
                    asset = root / relative_path
                    asset.parent.mkdir(parents=True, exist_ok=True)
                    asset.touch()
                    self.assertEqual(resolve_control_asset(root, name), asset.resolve())

            (root / "dist/static/assets/index-old.js").touch()
            (root / "dist/static/assets/index-old.css").touch()
            (root / "classic/hub-mark.png").touch()
            (root / CONTROL_INDEX).touch()
            for name in (
                "hub-mark.png",
                "assets/index-old.js",
                "assets/index-old.css",
                "assets/../assets/classic-features.js",
                "../classic/app.js",
                "index.html",
                "src/main.js",
            ):
                with self.subTest(name=name):
                    self.assertIsNone(resolve_control_asset(root, name))


if __name__ == "__main__":
    unittest.main()
