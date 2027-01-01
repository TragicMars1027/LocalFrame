"""Qt integration tests with real SQLite and deterministic offline detections."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["LOCALFRAME_UI_TEST"] = "1"
from PIL import Image
from PySide6.QtCore import QEvent, QSettings, QTimer
from PySide6.QtWidgets import QApplication
import face_groups
import main


class PeopleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data_temp = tempfile.TemporaryDirectory(); self.addCleanup(self.data_temp.cleanup)
        self.storage_patch = patch("app_storage.data_root", return_value=Path(self.data_temp.name)); self.storage_patch.start(); self.addCleanup(self.storage_patch.stop)
        prefs = QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat)
        prefs.setValue("motion", "off")
        with patch.object(main, "QSettings", return_value=prefs):
            self.win = main.MainWindow()
        self.addCleanup(self.win.close); self.view = self.win.people
        self.win.root = self.root
        for name in ("合照.png", "solo.png"):
            Image.new("RGB", (40,30)).save(self.root / name)
        self.win.scan(); self.wait(lambda: self.win.catalog and not self.win.workers)

    def wait(self, condition):
        deadline = time.monotonic() + 8
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents(); time.sleep(.005)
        self.assertTrue(condition(), self.view.status.text())

    def idle(self): self.wait(lambda: self.view.worker is None)

    def test_edit_and_browse_isolated_from_cards(self):
        p, w = self.view, self.win
        cards, catalog = w.cards, w.catalog
        w.mode.setCurrentIndex(3); self.assertTrue(p.isVisible()); self.assertTrue(w.card_controls.isVisible())
        db = Path(face_groups.root_data_dir("faces", self.root)) / "faces.sqlite3"
        self.assertFalse(db.exists()); self.assertFalse(p.toggle.isChecked())
        a = face_groups.Detection((1,1,6,6), (1,0)); b = face_groups.Detection((17,1,6,6), (0,1))
        guithread = threading.get_ident()
        def detect(path):
            self.assertNotEqual(guithread, threading.get_ident())
            return [a,b] if path.name == "合照.png" else [a]
        with patch.object(face_groups,"FaceEngine") as engine:
            engine.return_value.detect.side_effect = detect
            p.toggle.click(); self.idle(); self.assertEqual(p.groups.count(),2); self.assertTrue(db.exists())
            if p.members.count() != 2: p.groups.setCurrentIndex(1); self.idle()
            self.assertEqual(p.members.count(),2)
            p.preview_member(p.members.item(0)); self.wait(lambda:p.preview_worker is None)
            self.assertFalse(p.photo.pixmap().isNull())
            with patch.object(main.QInputDialog,"getText",return_value=("青", True)): p.rename.click()
            self.idle(); self.assertTrue(any(g.name == "青" for g in p.group_records))
            p.members.item(0).setSelected(True)
            with patch.object(main.QInputDialog,"getText",return_value=("新",True)): p.split.click()
            self.idle(); self.assertEqual(p.groups.count(),3); self.assertEqual(p.members.count(),1)
            p.members.item(0).setSelected(True)
            target_id = next(g.id for g in p.group_records if g.name == "青")
            target_label = next(label for gid, label in p.named_target_groups() if gid == target_id)
            with patch.object(main.QInputDialog,"getItem",return_value=(target_label,True)): p.move_selected.click()
            self.idle(); self.assertEqual(p.groups.count(),2); self.assertEqual(p.members.count(),2)
            self.assertTrue(all(m.path.endswith(("合照.png", "solo.png")) for m in [p.members.item(i).data(p.role) for i in range(p.members.count())]))
            p.toggle.click(); self.assertTrue(db.exists()); p.toggle.click(); self.idle()
            self.assertEqual(engine.return_value.detect.call_count,2); self.assertTrue(any(g.name == "青" for g in p.group_records))
            target_item = p.members.item(0)
            p.preview_member(target_item); self.wait(lambda:p.preview_worker is None)
            target_path = Path(target_item.data(p.role).path)
            p.open_member()
            self.app.processEvents()
            self.assertEqual(w.mode.currentIndex(), 0)
            self.assertEqual(w.current_card().files[w.file_index].path, target_path)
        w.mode.setCurrentIndex(0); self.assertFalse(p.isVisible()); self.assertTrue(w.card_controls.isVisible())
        self.assertIs(w.cards,cards); self.assertIs(w.catalog,catalog); self.assertFalse(catalog.get_state(cards[0]).person)

    def test_delete_group_button_removes_selected_local_group(self):
        p = self.view
        a = face_groups.Detection((1, 1, 6, 6), (1, 0))
        b = face_groups.Detection((17, 1, 6, 6), (0, 1))

        class ConfirmDeleteBox(main.QMessageBox):
            def exec(self):
                return 0

            def clickedButton(self):
                return self.delete_button

            def addButton(self, text, role):
                button = super().addButton(text, role)
                if text == "删除分组":
                    self.delete_button = button
                return button

        with patch.object(face_groups, "FaceEngine") as engine:
            engine.return_value.detect.side_effect = lambda path: [a, b] if path.name == "合照.png" else [a]
            p.toggle.click()
            self.idle()
            self.wait(lambda: p.groups.count() >= 2)
            group_id = p.groups.currentData()
            self.assertIsNotNone(group_id)

            with patch.object(main, "QMessageBox", ConfirmDeleteBox):
                p.delete_group.click()
            self.idle()

            self.assertFalse(any(g.id == group_id for g in p.group_records))
            self.assertTrue((self.root / "合照.png").exists())
            self.assertTrue((self.root / "solo.png").exists())
            self.assertIn("已删除", p.status.text())

    def test_lock_all_button_toggles_every_group(self):
        p = self.view
        a = face_groups.Detection((1, 1, 6, 6), (1, 0))
        b = face_groups.Detection((17, 1, 6, 6), (0, 1))
        with patch.object(face_groups, "FaceEngine") as engine:
            engine.return_value.detect.side_effect = lambda path: [a, b] if path.name == "合照.png" else [a]
            p.toggle.click(); self.idle()
            self.wait(lambda: p.groups.count() >= 2)
            self.assertTrue(p.lock_all_button.isEnabled())
            self.assertEqual(p.lock_all_button.text(), "一键锁定")
            self.assertEqual(len(p.group_records), 2)

            p.lock_all_button.click(); self.idle()
            self.assertTrue(all(g.locked for g in p.group_records))
            self.assertEqual(p.lock_all_button.text(), "一键解锁")
            self.assertIn("已锁定全部 2 个人物组", p.status.text())

            p.lock_all_button.click(); self.idle()
            self.assertFalse(any(g.locked for g in p.group_records))
            self.assertEqual(p.lock_all_button.text(), "一键锁定")
            self.assertIn("已解锁全部 2 个人物组", p.status.text())

    def test_group_tool_buttons_sit_above_group_lock_buttons(self):
        p = self.view
        panel = p.groups.parentWidget()
        self.assertEqual(p.scan_button.text(), "扫描人物")
        self.assertEqual(p.lock_all_button.text(), "一键锁定")
        self.assertEqual(p.rescan_button.text(), "重新扫描")
        self.assertEqual(p.delete_all_button.text(), "一键清除")
        for button in (p.scan_button, p.lock_all_button, p.rescan_button, p.delete_all_button):
            self.assertIs(button.parentWidget(), panel)
        # The top action row keeps only the enable checkbox; all action buttons
        # now live in the group panel above the row lock buttons.
        self.assertIsNot(p.toggle.parentWidget(), panel)

    def test_rescan_button_clears_old_marks_and_rescans(self):
        p = self.view
        a = face_groups.Detection((1, 1, 6, 6), (1, 0))
        b = face_groups.Detection((17, 1, 6, 6), (0, 1))

        class ConfirmRescanBox(main.QMessageBox):
            def exec(self):
                return 0

            def clickedButton(self):
                return self.rescan_button

            def addButton(self, text, role):
                button = super().addButton(text, role)
                if text == "清空并重新扫描":
                    self.rescan_button = button
                return button

        with patch.object(face_groups, "FaceEngine") as engine:
            engine.return_value.detect.side_effect = lambda path: [a, b] if path.name == "合照.png" else [a]
            p.toggle.click(); self.idle(); self.wait(lambda: len(p.group_records) == 2)
            initial_calls = engine.return_value.detect.call_count

            with patch.object(main, "QMessageBox", ConfirmRescanBox):
                p.rescan_button.click()
            self.idle(); self.wait(lambda: len(p.group_records) == 2)

            self.assertIn("重新扫描完成", p.status.text())
            self.assertEqual(engine.return_value.detect.call_count, initial_calls + 2)
            self.assertTrue(all(g.name is None and not g.locked for g in p.group_records))
            self.assertTrue((self.root / "合照.png").exists())
            self.assertTrue((self.root / "solo.png").exists())

    def test_rescan_button_preserves_locked_group_and_skips_its_photos(self):
        p = self.view
        a = face_groups.Detection((1, 1, 6, 6), (1, 0))
        b = face_groups.Detection((17, 1, 6, 6), (0, 1))

        class ConfirmRescanBox(main.QMessageBox):
            def exec(self):
                return 0

            def clickedButton(self):
                return self.rescan_button

            def addButton(self, text, role):
                button = super().addButton(text, role)
                if text == "清空并重新扫描":
                    self.rescan_button = button
                return button

        with patch.object(face_groups, "FaceEngine") as engine:
            engine.return_value.detect.side_effect = lambda path: [a, b] if path.name == "合照.png" else [a]
            p.toggle.click(); self.idle()
            self.wait(lambda: p.fill_snapshot is None and len(p.group_records) == 2 and p.groups.count() == 2)
            locked = next(g for g in p.group_records if g.photo_count == 1)
            index = next(i for i in range(p.groups.count()) if p.groups.item(i).data(p.role) == locked.id)
            row = p.groups.itemWidget(p.groups.item(index))
            row.lock_button.click()
            self.idle()
            self.wait(lambda: p.fill_snapshot is None and any(
                g.id == locked.id and g.locked for g in p.group_records
            ))
            locked_before = next(g for g in p.group_records if g.id == locked.id)
            self.assertTrue(locked_before.locked)
            engine.return_value.detect.reset_mock()

            with patch.object(main, "QMessageBox", ConfirmRescanBox):
                p.rescan_button.click()
            self.idle()
            self.wait(lambda: p.fill_snapshot is None and len(p.group_records) == 2)

            self.assertIn("重新扫描完成", p.status.text())
            self.assertEqual(
                [Path(call.args[0]).name for call in engine.return_value.detect.call_args_list],
                ["solo.png"],
            )
            locked_after = next(g for g in p.group_records if g.id == locked.id)
            self.assertEqual(
                (locked_after.name, locked_after.face_count, locked_after.photo_count,
                 bool(locked_after.locked)),
                (locked_before.name, locked_before.face_count, locked_before.photo_count, True),
            )
            self.assertTrue((self.root / "合照.png").exists())
            self.assertTrue((self.root / "solo.png").exists())

    def test_delete_all_button_removes_every_group_and_rescan_restores(self):
        p = self.view
        a = face_groups.Detection((1, 1, 6, 6), (1, 0))
        b = face_groups.Detection((17, 1, 6, 6), (0, 1))

        class ConfirmDeleteAllBox(main.QMessageBox):
            def exec(self):
                return 0

            def clickedButton(self):
                return self.delete_all_button

            def addButton(self, text, role):
                button = super().addButton(text, role)
                if text == "一键清除":
                    self.delete_all_button = button
                return button

        class ConfirmRescanBox(main.QMessageBox):
            def exec(self):
                return 0

            def clickedButton(self):
                return self.rescan_button

            def addButton(self, text, role):
                button = super().addButton(text, role)
                if text == "清空并重新扫描":
                    self.rescan_button = button
                return button

        with patch.object(face_groups, "FaceEngine") as engine:
            engine.return_value.detect.side_effect = lambda path: [a, b] if path.name == "合照.png" else [a]
            p.toggle.click(); self.idle()
            self.wait(lambda: p.fill_snapshot is None and len(p.group_records) == 2 and p.groups.count() == 2)
            locked = next(g for g in p.group_records if g.photo_count == 1)
            index = next(i for i in range(p.groups.count()) if p.groups.item(i).data(p.role) == locked.id)
            p.groups.itemWidget(p.groups.item(index)).lock_button.click()
            self.idle()
            self.wait(lambda: p.fill_snapshot is None and any(
                g.id == locked.id and g.locked for g in p.group_records
            ))

            self.assertEqual(p.delete_all_button.text(), "一键清除")
            with patch.object(main, "QMessageBox", ConfirmDeleteAllBox):
                p.delete_all_button.click()
            self.idle()
            self.wait(lambda: p.fill_snapshot is None and len(p.group_records) == 1)

            self.assertIn("已删除全部未锁定人物组", p.status.text())
            self.assertIn("已锁定的 1 个组保持不变", p.status.text())
            self.assertEqual((p.group_records[0].id, bool(p.group_records[0].locked)),
                             (locked.id, True))
            self.assertEqual(p.groups.count(), 1)
            self.assertTrue(p.delete_all_button.isEnabled())
            self.assertTrue((self.root / "合照.png").exists())
            self.assertTrue((self.root / "solo.png").exists())

            with patch.object(main, "QMessageBox", ConfirmRescanBox):
                p.rescan_button.click()
            self.idle(); self.wait(lambda: len(p.group_records) == 2)
            self.assertIn("重新扫描完成", p.status.text())
            self.assertTrue(any(g.id == locked.id and g.locked for g in p.group_records))

    def test_group_selection_shows_thumbnails_without_double_click(self):
        p = self.view
        a = face_groups.Detection((2, 2, 30, 24), (1, 0)); b = face_groups.Detection((2, 2, 30, 24), (0, 1))
        def detect(path): return [a, b] if path.name == "合照.png" else [a]
        with patch.object(face_groups, "FaceEngine") as engine:
            engine.return_value.detect.side_effect = detect
            p.toggle.click(); self.idle()
            self.wait(lambda: p.groups.count() >= 2)
            if p.members.count() != 2:
                p.groups.setCurrentIndex(1)
                self.idle()
            self.wait(lambda: p.members.count() == 2 and not p.thumb_queue and p.thumb_worker is None)
            pix = p.members.item(0).icon().pixmap(p.THUMB_SIZE, p.THUMB_SIZE)
            self.assertFalse(pix.isNull())
            center = pix.toImage().pixelColor(p.THUMB_SIZE // 2, p.THUMB_SIZE // 2)
            self.assertNotEqual(center.name(), "#2b2e33")  # 已换成真实人像缩略图而非占位图
            self.assertEqual(p.photo.isVisible(), False)   # 没有双击，也没有自动弹出大图

    def test_member_double_click_opens_gallery_from_grid_or_preview(self):
        p, w = self.view, self.win
        a = face_groups.Detection((1, 1, 6, 6), (1, 0))
        b = face_groups.Detection((17, 1, 6, 6), (0, 1))
        with patch.object(face_groups, "FaceEngine") as engine:
            engine.return_value.detect.side_effect = lambda path: [a, b] if path.name == "合照.png" else [a]
            w.mode.setCurrentIndex(3)
            p.toggle.click(); self.idle()
            if p.members.count() == 0:
                p.groups.setCurrentIndex(1); self.idle()
            self.assertGreater(p.members.count(), 0)
            item = p.members.item(0)
            target_path = Path(item.data(p.role).path)

            p.preview_member(item)
            self.wait(lambda: p.preview_worker is None and not p.photo.pixmap().isNull())
            event = QEvent(QEvent.Type.MouseButtonDblClick)
            self.assertTrue(p.eventFilter(p.photo, event))
            self.wait(lambda: w.mode.currentIndex() == 0)
            self.assertEqual(w.current_card().files[w.file_index].path, target_path)

            w.mode.setCurrentIndex(3)
            self.app.processEvents()
            p.members.itemDoubleClicked.emit(item)
            self.wait(lambda: w.mode.currentIndex() == 0)
            self.assertEqual(w.current_card().files[w.file_index].path, target_path)

    def test_external_model_override_and_bundled_fallback(self):
        with patch.dict(os.environ,{"LOCALFRAME_MODEL_DIR":str(self.root / "missing-models")}):
            with patch.object(main.sys,"_MEIPASS",str(self.root),create=True):
                bundled=self.root / "models"
                self.assertEqual(main.face_model_paths()[0].parent,bundled)
                external=self.root / "external-models"; external.mkdir()
                names=("det_10g.onnx","w600k_r50.onnx")
                for name in names: (external/name).touch()
                with patch.dict(os.environ,{"LOCALFRAME_MODEL_DIR":str(external)}):
                    self.assertEqual(tuple(main.face_model_paths()),tuple(external/name for name in names))
                    (external/names[1]).unlink()
                    self.assertEqual(main.face_model_paths()[0].parent,bundled)

    def test_missing_models_and_reactive_close(self):
        with patch.object(main.sys,"_MEIPASS",str(self.root),create=True):
            with patch.dict(os.environ,{"LOCALFRAME_MODEL_DIR":str(self.root / "missing-models")}):
                self.view.toggle.click(); self.idle()
                self.assertIn("不可用", self.view.status.text()); self.assertTrue(self.win.cards)
        ticks = []; threads = []; closed = threading.Event()
        old = self.win.catalog.db.close
        def slow_close():
            threads.append(threading.get_ident()); time.sleep(.18); old(); closed.set()
        timer = QTimer(); timer.timeout.connect(lambda:ticks.append(1)); timer.start(10)
        with patch.object(self.win.catalog.db,"close",side_effect=slow_close): self.win.close()
        timer.stop(); self.assertTrue(closed.is_set()); self.assertNotEqual(threads,[threading.get_ident()]); self.assertGreater(len(ticks),2)

    def test_cancel_background_scan(self):
        p = self.view; entered = threading.Event(); release = threading.Event()
        def detect(path):
            entered.set(); release.wait(5); return []
        with patch.object(face_groups,"FaceEngine") as engine:
            engine.return_value.detect.side_effect = detect
            p.toggle.click(); self.wait(entered.is_set); p.scan_button.click(); release.set(); self.idle()
            self.assertIn("取消",p.status.text()); self.assertEqual(engine.return_value.detect.call_count,1)

    def test_group_cards_show_thumbnail_above_name_and_scroll_smoothly(self):
        from PySide6.QtWidgets import QListWidget
        for index in range(2, 10):
            Image.new("RGB", (40, 30), (30 + index * 20, 80, 120)).save(
                self.root / f"card{index}.png"
            )
        self.win.scan()
        self.wait(lambda: self.win.catalog
                  and sum(len(card.files) for card in self.win.cards) == 10
                  and not self.win.workers)
        p = self.view
        self.win.show(); self.win.mode.setCurrentIndex(3)
        self.app.processEvents()

        def detect(path):
            name = path.name
            if name.startswith("card"):
                index = int(name[4:-4])
            elif name == "solo.png":
                index = 1
            else:
                index = 0
            vector = [0.0] * 10
            vector[index] = 1.0
            return [face_groups.Detection((1, 1, 6, 6), tuple(vector), (), 80.0 + index * 15)]

        with patch.object(face_groups, "FaceEngine") as engine:
            engine.return_value.detect.side_effect = detect
            p.toggle.click()
            self.wait(lambda: p.worker is None and p.fill_snapshot is None
                      and p.groups.count() == 10)
            self.wait(lambda: p.cover_worker is None and not p.cover_queue)
            self.app.processEvents()
            self.assertEqual(p.groups.viewMode(), QListWidget.ViewMode.IconMode)
            row = p.groups.itemWidget(p.groups.item(0))
            self.assertEqual(row.label.text(), "待命名")
            self.assertNotIn("#", row.label.text())
            self.assertFalse(row.thumb.pixmap().isNull())
            self.assertLess(row.thumb.geometry().bottom(), row.label.geometry().top())
            self.assertLessEqual(row.lock_button.width(), row.width())
            rect0 = p.groups.visualItemRect(p.groups.item(0))
            rect1 = p.groups.visualItemRect(p.groups.item(1))
            self.assertEqual(rect0.top(), rect1.top())
            self.assertGreater(rect1.left(), rect0.left())
            self.assertGreater(p.groups.verticalScrollBar().maximum(), 0)

            bar = p.groups.verticalScrollBar()
            start = bar.value()
            main.set_motion_enabled(True)
            try:
                self.assertTrue(p.groups.scroll_by_pixels(180, animate=True))
                self.assertTrue(p.groups.is_scroll_animating())
                self.wait(lambda: bar.value() > start + 120)
            finally:
                main.set_motion_enabled(False)

    def test_matching_prompt_and_primary_button_guidance(self):
        main.set_motion_enabled(False)
        self.win._apply_face_label_payload({
            "name": "青", "face_ids": [], "auto_matched": 7,
            "groups": [], "names": {},
        })
        self.assertEqual(
            self.win.statusBar().currentMessage(), "已检测到7个相似人脸，已自动命名"
        )
        self.assertEqual(self.win.save_person_button.objectName(), "primary")
        self.assertEqual(self.view.scan_button.objectName(), "primaryCompact")
        self.assertEqual(self.view.rename.objectName(), "primary")
        self.assertEqual(self.view.organize_folders.objectName(), "primary")
        self.assertEqual(self.win.person_popup.all_button.objectName(), "primary")
        css = main.build_style()
        start = css.index("QFrame#sidebar QPushButton#primary")
        sidebar_rule = css[start:css.index("}", start) + 1]
        self.assertIn("background:", sidebar_rule)
        self.assertNotIn("transparent", sidebar_rule)

