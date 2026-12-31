"""Exercise GUI scheduling with real Qt widgets and synthetic scan snapshots."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["LOCALFRAME_UI_TEST"] = "1"
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication
from archive_core import FileEntry, MarkState, MediaCard, ScanResult
import main


class LargeCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data_temp = tempfile.TemporaryDirectory(); self.addCleanup(self.data_temp.cleanup)
        self.storage_patch = patch("app_storage.data_root", return_value=Path(self.data_temp.name))
        self.storage_patch.start(); self.addCleanup(self.storage_patch.stop)
        prefs = QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat)
        prefs.setValue("motion", "off")
        with patch.object(main, "QSettings", return_value=prefs):
            self.w = main.MainWindow()
        self.addCleanup(self.w.close); self.w.root = self.root
        self.w.load_preview = lambda *args: None

    def wait(self, predicate):
        until = time.monotonic() + 15
        while not predicate() and time.monotonic() < until:
            self.app.processEvents(); time.sleep(.001)
        self.assertTrue(predicate())

    def scan(self, keys):
        files = tuple(FileEntry(self.root / name, 1, 0) for name in ("a.raw", "b.raw"))
        cards = [MediaCard(str(i), f"frame-{i:05d}", self.root, files, None) for i in keys]
        state = MarkState()
        states = {c.key: {None: state, files[0].path: state, files[1].path: state} for c in cards}
        self.w.scan_generation += 1
        self.w.scanned((ScanResult(cards=cards), SimpleNamespace(close=lambda: None), states,
                        main.catalog_index(self.root, cards)), self.w.scan_generation)

    def ready(self):
        return self.w.population is None and self.w.filter_cursor is None and not self.w.search_timer.isActive()

    def test_population_and_filter_yield_on_twenty_thousand_cards(self):
        w = self.w; self.scan(range(20000))
        counts = []; QTimer.singleShot(0, lambda: counts.append(w.cards_view.count()))
        w.select_card(19999); self.assertEqual(w.current_index, -1)
        self.wait(self.ready)
        self.assertTrue(0 < counts[0] < 20000); self.assertEqual(w.cards_view.count(), 20000)
        w.select_card(15000)
        fired = []; cursors = []; timer = QTimer(w, interval=1)
        timer.timeout.connect(lambda: cursors.append(w.filter_cursor)); timer.start()
        w.search_timer.timeout.connect(lambda: fired.append(w.search.text()))
        for i in range(25): w.search.setText(str(i))
        w.search.setText("FRAME-149")
        self.assertIsNone(w.filter_cursor); self.assertEqual(w.current_index, 15000)
        self.wait(self.ready); timer.stop()
        self.assertEqual(fired, ["FRAME-149"])
        self.assertTrue(any(c is not None and 0 < c < 20000 for c in cursors))
        self.assertEqual(w.visible_rows, list(range(14900, 15000)))
        self.assertEqual(w.current_index, 14900)
        self.assertTrue(w.cards_view.item(15000).isHidden())
        w.select_card(14901); self.assertEqual(w.current_index, 14901)

    def test_rescan_replaces_unfinished_jobs_and_preserves_format(self):
        w = self.w; self.scan(range(3)); w.select_card(2); w.files.setCurrentIndex(1)
        self.scan(range(5000, 9000)); self.assertIsNotNone(w.population)
        self.scan([4, 2, 1]); self.app.processEvents()
        self.assertEqual((w.cards_view.count(), w.current_card().key, w.file_index), (3, "2", 1))

    def test_people_snapshot_yields_and_resets(self):
        p = self.w.people; p.set_source(self.root, ())
        groups = [SimpleNamespace(id=i, name="group", photo_count=1, face_count=1) for i in range(650)]
        members = [SimpleNamespace(id=i, path=self.root / "a.raw", bbox=(1, 2, 3, 4)) for i in range(1250)]
        def finish():
            w = main.PeopleWorker(self.root, p.generation, "members", (), 0)
            w.snapshot = groups, 603, members; p.worker = w; self.w.workers.append(w); p.finished()
        finish(); counts = []; QTimer.singleShot(0, lambda: counts.append(p.members.count()))
        self.wait(lambda: p.fill_snapshot is None)
        self.assertTrue(0 < counts[0] < len(members)); self.assertEqual(p.groups.currentData(), 603)
        self.assertEqual(p.members.item(1249).data(p.role).id, 1249)
        finish(); p.set_source(None, ()); self.app.processEvents()
        self.assertEqual((p.groups.count(), p.members.count()), (0, 0))
