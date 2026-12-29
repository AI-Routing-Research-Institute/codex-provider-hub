import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from local_proxy import tray_icon


class FakeIcon:
    def __init__(self, name, image, title, menu):
        self.icon = image
        self._message_handlers = {}

    def _assert_image(self):
        self._icon_image = mock.Mock()


class TrayIconTests(unittest.TestCase):
    def create_icon(self, platform):
        with (
            mock.patch.object(tray_icon, "sys", SimpleNamespace(platform=platform)),
            mock.patch.dict(sys.modules, {"pystray": SimpleNamespace(Icon=FakeIcon)}),
        ):
            return tray_icon.create_tray_icon("Hub", menu=None)

    def test_taskbar_uses_system_setting_and_defaults_to_dark(self):
        winreg = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"winreg": winreg}):
            winreg.QueryValueEx.return_value = (1, 4)
            self.assertTrue(tray_icon._windows_light_theme())
            winreg.QueryValueEx.assert_called_once_with(mock.ANY, "SystemUsesLightTheme")
            winreg.QueryValueEx.return_value = (0, 4)
            self.assertFalse(tray_icon._windows_light_theme())
            winreg.OpenKey.side_effect = FileNotFoundError
            self.assertFalse(tray_icon._windows_light_theme())

    def test_desktop_mark_preserves_png_alpha_at_full_size(self):
        from PIL import Image

        with Image.open(tray_icon.CONTROL_ASSET_DIR / "classic" / "hub-mark.png") as source:
            self.assertEqual(source.format, "PNG")
            self.assertEqual(source.size, (1024, 1024))
            template = tray_icon.create_app_icon(1024, background=None, ink="black")
            self.assertEqual(template.getchannel("A").tobytes(), source.getchannel("A").tobytes())

    def test_windows_switches_in_place_once_per_change(self):
        with mock.patch.object(tray_icon, "_windows_light_theme", return_value=True) as light:
            icon = self.create_icon("win32")
            initial = icon.icon
            self.assertEqual(initial.getpixel((32, 32)), (255, 255, 255, 255))
            self.assertEqual(initial.getpixel((7, 32)), (0, 0, 0, 255))
            self.assertEqual(initial.getpixel((0, 0))[3], 0)
            light.return_value = False
            icon._message_handlers[0x001A](0, 0)
            dark = icon.icon
            self.assertEqual(dark.getpixel((32, 32)), (0, 0, 0, 255))
            self.assertEqual(dark.getpixel((7, 32)), (255, 255, 255, 255))
            icon._message_handlers[0x031A](0, 0)
            self.assertIs(icon.icon, dark)
            light.return_value = True
            icon._message_handlers[0x031A](0, 0)
            self.assertEqual(icon.icon.tobytes(), initial.tobytes())

    def test_macos_marks_each_native_image_as_a_transparent_template(self):
        icon = self.create_icon("darwin")
        self.assertEqual(icon.icon.getpixel((32, 32))[3], 0)
        self.assertEqual(icon.icon.getpixel((7, 32)), (0, 0, 0, 255))
        for _ in range(2):
            icon._assert_image()
            icon._icon_image.setTemplate_.assert_called_once_with(True)
