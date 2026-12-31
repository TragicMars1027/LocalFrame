from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PIL import Image

import main


class AppIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_bundled_icon_exists_with_windows_sizes(self):
        root = Path(__file__).resolve().parent
        ico = root / "assets" / "localframe.ico"
        png = root / "assets" / "localframe.png"
        self.assertTrue(ico.is_file())
        self.assertTrue(png.is_file())

        with Image.open(ico) as image:
            sizes = set(image.info.get("sizes", []))
        self.assertIn((16, 16), sizes)
        self.assertIn((32, 32), sizes)
        self.assertIn((256, 256), sizes)

        icon = main.app_icon()
        self.assertFalse(icon.isNull())
        self.assertFalse(icon.pixmap(64, 64).isNull())


if __name__ == "__main__":
    unittest.main()
