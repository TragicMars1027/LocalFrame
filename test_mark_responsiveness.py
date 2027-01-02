"""End-to-end regressions for blocking I/O and FIFO mark persistence."""
import threading
import sqlite3
from contextlib import closing
import time
import unittest
from unittest.mock import patch
import test_ui as ui
import archive_core as core
from PySide6.QtCore import QTimer


class ResponsivenessTests(unittest.TestCase):
    setUpClass = classmethod(ui.LocalFrameUITests.setUpClass.__func__)
    def setUp(self):
        self.storage_temp=__import__("tempfile").TemporaryDirectory(); self.addCleanup(self.storage_temp.cleanup)
        self.storage_patch=patch("app_storage.data_root",return_value=__import__("pathlib").Path(self.storage_temp.name))
        self.storage_patch.start(); self.addCleanup(self.storage_patch.stop)
        ui.LocalFrameUITests.setUp(self)
    tearDown = ui.LocalFrameUITests.tearDown
    pump_until = ui.LocalFrameUITests.pump_until

    def test_large_directory_is_one_fifo_job_and_refilters(self):
        w = self.window
        first = w.current_card()
        cards = [first]
        for i in range(1, 2000):
            entry = core.FileEntry(self.root / f"group{i}.png", 1, 0)
            cards.append(core.MediaCard(str(i), str(i), self.root, (entry,), 0))
        states = {c.key: {None: core.MarkState(), c.files[0].path: core.MarkState()} for c in cards}
        db = core.Catalog(self.root)
        w.scanned((core.ScanResult(cards), db, states, ui.main.catalog_index(self.root, cards)), w.scan_generation)
        self.pump_until(lambda: w.population is None and w.filter_cursor is None, 5)
        session = w.catalog
        started, release = threading.Event(), threading.Event()
        beats, counts = [], []
        session.directory_refreshed.connect(counts.append)
        write_xmp = core.write_xmp
        def slow(path, state):
            if not started.is_set():
                started.set()
                if not release.wait(5): raise RuntimeError("GUI stalled")
            return write_xmp(path, state)
        with patch.object(core, "write_xmp", slow), patch.object(ui.main.QInputDialog, "getText", return_value=("Ada", True)), patch.object(session.writer, "submit", wraps=session.writer.submit) as submit:
            try:
                before = time.monotonic()
                QTimer.singleShot(0, lambda: beats.append(time.monotonic() - before))
                w.batch_person()
                self.pump_until(lambda: beats and started.is_set(), 2)
                self.assertLess(beats[0], 1)
                self.assertEqual((submit.call_count, len(session.pending)), (1, 1))
                w.rating(4)
                w.search.setText("Ada")
                w.filter()
                self.pump_until(lambda: w.filter_cursor is None, 3)
                self.assertFalse(w.visible_rows)
            finally: release.set()
            self.pump_until(lambda: not session.pending and w.filter_cursor is None, 60)
        self.assertEqual(counts, [2000])
        self.assertEqual(w.visible_rows, list(range(2000)))
        self.assertEqual(session.get_state(first), core.MarkState(rating=4, person="Ada"))
        with closing(sqlite3.connect(db.path)) as reopened:
            self.assertEqual(reopened.execute("SELECT COUNT(*) FROM card_marks WHERE person=?", ("Ada",)).fetchone()[0], 2000)
        self.assertEqual(core.read_xmp(first.files[0].path), session.get_state(first))
        self.assertEqual(core.read_xmp(cards[-1].files[0].path).person, "Ada")
        w.close()
        self.pump_until(lambda: not w.workers and not session.pending, 5)
        session.close().result(timeout=5)
        self.assertIsNone(db.db)

    def test_scan_waits_for_bulk_and_later_mark_after_partial_failure(self):
        w = self.window
        session, card = w.catalog, w.current_card()
        started, release = threading.Event(), threading.Event()
        original = session.db.apply_to_card
        notices = []; session.notice.connect(notices.append)
        def fail_after_commit(c, field, value):
            notes = original(c, field, value)
            if field == "person":
                started.set()
                if not release.wait(5): raise RuntimeError("GUI stalled")
                raise OSError("after commit")
            return notes
        with patch.object(session.db, "apply_to_card", fail_after_commit):
            try:
                session.apply_person_to_directory(w.cards, card.directory, "Ada")
                self.pump_until(started.is_set, 2)
                w.rating(3); w.scan()
                self.assertTrue(w.scan_waiting)
                self.assertIsNone(w.scan_worker)
            finally: release.set()
            self.pump_until(lambda: w.catalog is not session and w.scan_worker is None, 8)
        self.assertTrue(any("after commit" in note for note in notices))
        expected = core.MarkState(rating=3, person="Ada")
        self.assertEqual(session.get_state(card), expected)
        self.assertEqual(w.catalog.get_state(card), expected)
        self.assertEqual(core.read_xmp(self.image_path), expected)

    def test_slow_sidecar_does_not_block_marks_filter_or_timer(self):
        w = self.window
        started, release = threading.Event(), threading.Event()
        writes, beats = [], []
        original = core.write_xmp
        def slow(path, state):
            writes.append((threading.get_ident(), state.flag))
            started.set()
            if not release.wait(3): raise RuntimeError("GUI stalled during write")
            original(path, state)
        with patch.object(core, "write_xmp", slow):
            try:
                w.keep_button.click()
                self.pump_until(started.is_set, 2)
                w.reject_button.click()
                w.set_mark_filter_option('reject', 'include')
                self.assertTrue(w.reject_button.isChecked())
                self.assertFalse(w.cards_view.item(0).isHidden())
                QTimer.singleShot(0, lambda: beats.append(True))
                self.pump_until(lambda: bool(beats), 1)
                self.assertNotEqual(writes[0][0], threading.get_ident())
            finally: release.set()
            self.pump_until(lambda: not w.catalog.pending, 4)
        self.assertEqual([v for _,v in writes], ["keep", "reject"])
        self.assertEqual(core.read_xmp(self.image_path).flag, "reject")
        self.assertEqual(w.catalog.db.get_state(w.current_card()).flag, "reject")

    def test_failed_write_rolls_back_without_removing_later_rating(self):
        w = self.window
        original = w.catalog.db.apply_to_card
        def fail_flag(card, field, value):
            if field == "flag": raise OSError("simulated failure")
            return original(card, field, value)
        notices = []; w.catalog.notice.connect(notices.append)
        with patch.object(w.catalog.db, "apply_to_card", fail_flag):
            w.keep_button.click(); w.rating(4)
            self.pump_until(lambda: not w.catalog.pending, 4)
        self.assertEqual(w.catalog.get_state(w.current_card()), core.MarkState(rating=4))
        self.assertFalse(w.keep_button.isChecked())
        self.assertTrue(any("simulated failure" in msg for msg in notices))

    def test_close_drains_last_mark_and_pumps_events(self):
        w = self.window
        release = threading.Event()
        original = core.write_xmp
        def slow(*args):
            if not release.wait(2): raise OSError("close blocked GUI")
            original(*args)
        with patch.object(core, "write_xmp", slow):
            w.keep_button.click(); QTimer.singleShot(30, release.set)
            w.close()
        self.assertEqual(core.read_xmp(self.image_path).flag, "keep")

    def test_mark_session_close_queues_checkpoint_after_pending_write(self):
        w = self.window
        session = w.catalog
        started, release, beat = threading.Event(), threading.Event(), []
        checkpoint_threads, order = [], []
        original_write = core.write_xmp
        original_close = core.Catalog.close
        def slow_write(path, state):
            order.append(("write", threading.get_ident()))
            started.set()
            if not release.wait(3): raise RuntimeError("write stalled")
            return original_write(path, state)
        def slow_close(db):
            checkpoint_threads.append(threading.get_ident())
            order.append(("close", threading.get_ident()))
            return original_close(db)
        with patch.object(core, "write_xmp", slow_write), patch.object(core.Catalog, "close", slow_close):
            w.keep_button.click()
            self.pump_until(started.is_set, 2)
            future = session.close()
            self.assertFalse(future.done())
            QTimer.singleShot(0, lambda: beat.append(True))
            self.pump_until(lambda: bool(beat), 1)
            self.assertEqual(checkpoint_threads, [])
            self.assertFalse(future.done())
            release.set()
            self.pump_until(future.done, 3)
            future.result(timeout=0)
            self.pump_until(lambda: not session.pending, 1)
        self.assertEqual(len(checkpoint_threads), 1)
        self.assertEqual([kind for kind, _ in order], ["write", "close"])
        self.assertEqual(order[0][1], order[1][1])
        self.assertNotEqual(checkpoint_threads[0], threading.get_ident())
        self.assertIsNone(session.db.db)
        self.assertEqual(core.read_xmp(self.image_path).flag, "keep")

    def test_catalog_close_async_keeps_reopen_safe_and_nonblocking(self):
        catalog = core.Catalog(self.root)
        card = self.window.current_card()
        catalog.apply_to_card(card, "flag", "reject")
        started, release, beats = threading.Event(), threading.Event(), []
        original = core.Catalog.close
        def slow_close(db):
            if db is catalog:
                started.set()
                if not release.wait(3): raise RuntimeError("checkpoint stalled")
            return original(db)
        with patch.object(core.Catalog, "close", slow_close):
            future = catalog.close_async()
            self.assertFalse(future.done())
            QTimer.singleShot(0, lambda: beats.append(True))
            self.pump_until(lambda: started.is_set() and bool(beats), 2)
            reopened = core.Catalog(self.root)
            self.assertEqual(reopened.get_state(card).flag, "reject")
            try: self.assertNotEqual(reopened.db.execute("PRAGMA integrity_check").fetchone()[0], "")
            finally: reopened.close()
            release.set(); future.result(timeout=3)
        self.assertIsNone(catalog.db)

    def test_reconciliation_allows_cancel_without_losing_selection(self):
        w = self.window
        old = w.catalog
        started, release = threading.Event(), threading.Event()
        threads = []
        reconcile = core.Catalog.reconcile
        def slow(db, card):
            threads.append(threading.get_ident()); started.set()
            release.wait(3)
            return reconcile(db, card)
        with patch.object(core.Catalog, "reconcile", slow):
            try:
                w.scan(); self.pump_until(started.is_set, 2)
                w.cancel_scan()
                self.assertNotEqual(threads[0], threading.get_ident())
            finally: release.set()
            self.pump_until(lambda: w.scan_worker is None, 4)
        self.assertIs(w.catalog, old)
        self.assertTrue(w.scan_button.isEnabled())
        self.assertEqual(w.current_card().files[0].path, self.image_path)
