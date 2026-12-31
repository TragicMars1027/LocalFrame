import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFrame, QListWidget, QStyleOptionViewItem
from film_widgets import FilmCaptionDelegate, FormatButtons, size_filmstrip


class FilmWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_caption_keeps_full_model_and_format_line(self):
        view = QListWidget()
        view.setViewMode(view.ViewMode.IconMode)
        view.setWrapping(False)
        frame = QFrame()
        delegate = FilmCaptionDelegate(view)
        view.setItemDelegate(delegate)
        text = "◆  4/5  " + "中文照片_long_name_" * 8 + "0042.JPG\nJPG / NEF"
        view.addItems([text, "a.jpg\nJPG"])
        view.resize(420, 230)
        view.show()
        for size in (72, 104, 128, 160):
            size_filmstrip(view, frame, size)
            view.doItemsLayout()
            self.app.processEvents()
            cell = view.visualItemRect(view.item(0))
            self.assertGreaterEqual(cell.width() - 16, view.fontMetrics().horizontalAdvance(text.splitlines()[0]))
            self.assertGreaterEqual(cell.height() - view.iconSize().height() - 12,
                                    2 * view.fontMetrics().lineSpacing())
            self.assertGreater(view.horizontalScrollBar().maximum(), 0)
            self.assertGreater(view.visualItemRect(view.item(1)).left(), cell.right())
        self.assertEqual(view.item(0).text(), text)
        view.close()

    def test_thumbnail_pixels_keep_source_aspect_above_captions(self):
        from PySide6.QtGui import QColor, QIcon, QPixmap
        view = QListWidget()
        view.setViewMode(view.ViewMode.IconMode)
        view.setWrapping(False)
        view.setItemDelegate(FilmCaptionDelegate(view))
        size_filmstrip(view, QFrame(), 104)
        view.addItem("portrait.JPG\nJPG / NEF")
        view.resize(320, 180)
        view.show()
        for w, h in [(30, 90), (90, 30), (60, 60)]:
            photo = QPixmap(w, h)
            color = QColor("#d2096d")
            photo.fill(color)
            view.item(0).setIcon(QIcon(photo))
            view.doItemsLayout()
            self.app.processEvents()
            img = view.viewport().grab().toImage()
            pts = [(x, y) for y in range(img.height()) for x in range(img.width())
                   if img.pixelColor(x, y) == color]
            xs, ys = zip(*pts)
            bw, bh = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            self.assertLessEqual(abs(bw - bh * w / h), 3)
            self.assertGreaterEqual(view.visualItemRect(view.item(0)).bottom() - max(ys),
                                    2 * view.fontMetrics().lineSpacing())
        view.close()

    def test_splitter_updates_cached_preview_and_restores_expanded_height(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from PySide6.QtGui import QPixmap, QColor
        import main
        with tempfile.TemporaryDirectory() as folder, patch("main.settings_path", return_value=Path(folder)/"settings.ini"), patch.object(main.MainWindow, "_restore_source_root"):
            window = main.MainWindow()
            window.showNormal()
            window.resize(1400, 1000)
            self.app.processEvents()
            file = SimpleNamespace(path=Path("a.JPG"))
            card = SimpleNamespace(files=[file], preview_file=file, label="a")
            self.assertIn("a.JPG", window.caption(card))
            window.cards = [card]
            window.current_index = 0
            pix = QPixmap(90, 30)
            pix.fill(QColor("red"))
            window.cache[str(file.path)] = pix
            window.show_pix(window.preview, pix)
            before = window.preview.pixmap().size()
            split = window.film_splitter
            split.moveSplitter(split.sizes()[0] - 80, 1)
            self.app.processEvents()
            saved = split.sizes()[1]
            self.assertNotEqual(before, window.preview.pixmap().size())
            self.assertEqual(window.preview.pixmap().size(), window.preview.contentsRect().size())
            self.assertEqual(window.prefs.value("filmstripHeight", type=int), saved)
            window.film_toggle.click()
            for mode in (1, 2, 3, 0): window.mode.setCurrentIndex(mode)
            self.assertTrue(window.filmstrip_frame.isHidden())
            window.film_toggle.click()
            self.app.processEvents()
            self.assertEqual(split.sizes()[1], saved)
            window.prefs.sync()
            window.close()
            reopened = main.MainWindow()
            reopened.showNormal()
            reopened.resize(1400, 1000)
            self.app.processEvents()
            self.assertEqual(reopened.film_splitter.sizes()[1], saved)
            reopened.close()

    def test_formats_click_cycle_and_clear(self):
        buttons = FormatButtons()
        changes = []
        buttons.currentIndexChanged.connect(changes.append)
        for ext in ("JPG", "NEF", "XMP"):
            buttons.addItem(ext, "photo." + ext.lower())
        buttons.setCurrentIndex(0)
        buttons.group.button(1).click()
        buttons.group.button(1).click()
        buttons.setCurrentIndex(2)
        self.assertEqual(changes, [0, 1, 2])
        self.assertEqual(buttons.group.checkedId(), buttons.currentIndex())
        buttons.clear()
        self.assertEqual((buttons.count(), buttons.currentIndex()), (0, -1))

    def test_format_double_click_emits_file_activation_index(self):
        buttons = FormatButtons()
        activated = []
        buttons.addItem("PSD", "photo.psd", "D:/photos/photo.psd")
        buttons.addItem("JPG", "photo.jpg", "D:/photos/photo.jpg")
        buttons.fileActivated.connect(activated.append)

        QTest.mouseDClick(buttons.group.button(1), Qt.MouseButton.LeftButton)

        self.assertEqual(activated, [1])
        self.assertEqual(buttons.group.button(1).property("filePath"), "D:/photos/photo.jpg")
