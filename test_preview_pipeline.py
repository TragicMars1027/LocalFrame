import io, os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image, ImageCms
from archive_core import decode_image, decode_pixels
from PySide6.QtWidgets import QApplication, QLabel
from PySide6.QtGui import QPixmap
from main import MainWindow

class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def test_icc_alpha_and_palette(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.png"
            pic = Image.new("RGBA", (3, 2), (17, 129, 231, 63))
            profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
            pic.save(path, icc_profile=profile)
            for fast in (True, False):
                with Image.open(io.BytesIO(decode_image(path, fast=fast))) as got:
                    self.assertEqual(got.format, "PNG")
                    self.assertEqual(got.getpixel((0,0)), (17, 129, 231, 63))
            indexed = Image.new("P", (2, 1)); indexed.putpalette([0,0,0,20,100,220]); indexed.putpixel((1,0),1)
            indexed.save(path, transparency=0)
            got = decode_pixels(path); self.assertEqual(got.getpixel((0,0))[3], 0)
            self.assertEqual(got.getpixel((1,0)), (20,100,220,255))

    def test_exif_in_display_coordinates(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rotated.jpg"
            exif = Image.Exif(); exif[274] = 6
            Image.new("RGB", (600,200)).save(path, exif=exif)
            self.assertEqual(decode_pixels(path, (100,180)).size, (60,180))

    def test_burst_coalescing_and_stale_cache_hit(self):
        host = SimpleNamespace(preview=QLabel(), cache={}, preview_generation=0, show_pix=Mock(), _run_preview_worker=Mock())
        host._next_preview = lambda: MainWindow._next_preview(host)
        for i in range(100): MainWindow.load_preview(host, str(i))
        self.assertEqual(host._run_preview_worker.call_count, 1)
        self.assertEqual(host.preview_pending[0], "99")
        host.cache["cached"] = QPixmap(1,1); MainWindow.load_preview(host, "cached")
        MainWindow.preview_ready(host, "0", None, "old error", host.preview, generation=1)
        self.assertNotIn("old error", host.preview.text()); self.assertIsNone(host.preview_pending)
        host._next_preview(); self.assertEqual(host._run_preview_worker.call_count, 1)

if __name__ == "__main__": unittest.main()
