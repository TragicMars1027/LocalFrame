import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QColor, QImage, QPixmap, Qt
from PySide6.QtWidgets import QApplication, QLabel
from main import MainWindow, window_color


def render_preview(label):
    # Paint at one pixel per logical unit, independent of the screen framebuffer DPR.
    image = QImage(label.size(), QImage.Format.Format_ARGB32)
    image.fill(QColor("transparent"))
    label.render(image)
    return image.copy(label.contentsRect())


class PreviewMatteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_theme_change_matches_empty_and_fitted_mattes(self):
        label = QLabel(); label.setObjectName("preview"); label.setFrameStyle(QLabel.Shape.NoFrame); label.resize(240, 160)
        host = SimpleNamespace(preview=label, prefs=SimpleNamespace(value=lambda key, default: "fit"))
        photo_color = QColor("#ce3852")
        for dark in (False, True):
            host._dark_theme = dark
            expected = QColor(window_color(dark))
            label.clear(); MainWindow._update_preview_background(host)
            self.assertEqual(render_preview(label).pixelColor(20, 20), expected)
            for w, h in ((80, 160), (240, 80)):
                with self.subTest(dark=dark, size=(w, h)):
                    photo = QPixmap(w // 2, h // 2); photo.fill(photo_color)
                    MainWindow.show_pix(host, label, photo)
                    image = render_preview(label)
                    width, height = image.width(), image.height()
                    stage_w=min(width,int(height*1.5)); stage_h=min(height,int(width/1.5))
                    fitted=photo.scaled(stage_w,stage_h,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
                    fitted_w,fitted_h=fitted.width(),fitted.height()
                    left, top = (width - fitted_w) // 2, (height - fitted_h) // 2
                    # Check both matte bands, the fitted size and its centering.
                    # Fractional DPR can blend the two pixels straddling a fit edge.
                    for x in range(width):
                        if left and x in (left - 1, left, left + fitted_w - 1, left + fitted_w):
                            continue
                        color = photo_color if left <= x < left + fitted_w else expected
                        self.assertEqual(image.pixelColor(x, height // 2), color, f"x={x}")
                    for y in range(height):
                        if top and y in (top - 1, top, top + fitted_h - 1, top + fitted_h):
                            continue
                        color = photo_color if top <= y < top + fitted_h else expected
                        self.assertEqual(image.pixelColor(width // 2, y), color, f"y={y}")


if __name__ == "__main__":
    unittest.main()
