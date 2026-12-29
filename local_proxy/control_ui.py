from __future__ import annotations

from pathlib import Path


CONTROL_ASSET_DIR = Path(__file__).resolve().parents[1] / "proxy_static"
CONTROL_INDEX = "classic/index.html"
CONTROL_ASSETS = {
    "hub.svg": "classic/hub.svg",
    "app.js": "classic/app.js",
    "styles.css": "classic/styles.css",
    "assets/classic-features.js": "dist/static/assets/classic-features.js",
    "assets/classic-features.css": "dist/static/assets/classic-features.css",
}


def resolve_control_asset(asset_dir: Path, asset_name: str) -> Path | None:
    relative_path = CONTROL_ASSETS.get(asset_name)
    if relative_path is None:
        return None
    path = asset_dir / relative_path
    resolved = path.resolve()
    return resolved if resolved.is_relative_to(path.parent.resolve()) and resolved.is_file() else None
