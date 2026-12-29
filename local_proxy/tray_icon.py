"""Colour the desktop PNG without importing the HTTP application."""
import sys
from typing import Any

from local_proxy.control_ui import CONTROL_ASSET_DIR


def create_app_icon(
    size: int = 64, *, background: str | None = "#abbaff", ink: str = "#172249"
) -> Any:
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        raise RuntimeError("图标生成需要安装 Pillow") from exc

    with Image.open(CONTROL_ASSET_DIR / "classic" / "hub-mark.png") as source:
        mask = source.getchannel("A").resize((size, size), Image.Resampling.LANCZOS)
    icon = Image.new("RGBA", mask.size, background or ink)
    if background is None:
        icon.putalpha(mask)
        return icon

    # Draw the rounded tile at higher resolution to smooth tiny tray icons.
    side = min(size * 4, 1024)
    tile = Image.new("L", (side, side))
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, side - 1, side - 1), side / 4, fill=255)
    icon.paste(ink, mask=mask)
    icon.putalpha(tile.resize(mask.size, Image.Resampling.LANCZOS))
    return icon


def _windows_light_theme() -> bool:
    import winreg

    # The taskbar follows the system setting, independently of AppsUseLightTheme.
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            return winreg.QueryValueEx(key, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


def _windows_image(light: bool) -> Any:
    background, ink = ("white", "black") if light else ("black", "white")
    return create_app_icon(background=background, ink=ink)


def create_tray_icon(title: str, menu: Any) -> Any:
    """Create one themed icon for both early startup and normal tray mode."""
    import pystray

    name = "codex-local-proxy"
    if sys.platform == "darwin":
        class TemplateIcon(pystray.Icon):
            def _assert_image(self):
                super()._assert_image()
                self._icon_image.setTemplate_(True)

        image = create_app_icon(background=None, ink="black")
        return TemplateIcon(name, image, title, menu=menu)

    if sys.platform != "win32":
        return pystray.Icon(name, create_app_icon(), title, menu=menu)

    light = _windows_light_theme()
    icon = pystray.Icon(name, _windows_image(light), title, menu=menu)

    def refresh_theme(wparam, lparam):
        nonlocal light
        current = _windows_light_theme()
        if current != light:
            icon.icon = _windows_image(current)
            light = current

    # pystray's Win32 backend owns a top-level window that receives broadcasts.
    # Reuse its event loop so the callbacks end with the tray, without polling.
    handlers = getattr(icon, "_message_handlers", None)
    if handlers is not None:
        handlers[0x001A] = refresh_theme  # WM_SETTINGCHANGE
        handlers[0x031A] = refresh_theme  # WM_THEMECHANGED
    return icon
