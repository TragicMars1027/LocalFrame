from __future__ import annotations
import os, tempfile, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ['LOCALFRAME_UI_TEST'] = '1'

from PySide6.QtCore import QSettings, Qt, QPoint, QPointF, QEvent, QRect
from PySide6.QtTest import QTest
from PySide6.QtGui import QImage, QColor, QWheelEvent
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem
import face_groups
import main

class LocalFrameUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setApplicationName('LocalFrameUITest')
        cls.app.setOrganizationName('LocalFrameUITest')
        cls.app.setApplicationVersion('1.0.0')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data_temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'photos'
        self.root.mkdir()
        image = QImage(1200, 800, QImage.Format.Format_RGB32)
        image.fill(QColor('#d7e4f2'))
        self.image_path = self.root / 'landscape.png'
        self.assertTrue(image.save(str(self.image_path)))
        self.ini = Path(self.temp.name) / 'preferences.ini'
        self.storage_patch = patch("main.settings_path", return_value=self.ini)
        self.storage_patch.start(); self.addCleanup(self.storage_patch.stop)
        self.data_patch = patch("app_storage.data_root", return_value=Path(self.data_temp.name))
        self.data_patch.start(); self.addCleanup(self.data_patch.stop)
        preferences = QSettings(str(self.ini), QSettings.Format.IniFormat)
        preferences.setValue('fitMode','fit')
        preferences.setValue('theme','auto')
        preferences.setValue('motion','full')
        preferences.sync()
        with patch.object(main, "QSettings", return_value=preferences):
            self.window = main.MainWindow()
        self.window.root = self.root
        self.window.show()
        self.window.scan()
        self.pump_until(lambda: bool(self.window.cards) and self.window.catalog is not None, 5)
        self.pump_until(lambda: self.window.preview.pixmap() is not None and not self.window.preview.pixmap().isNull(), 5)

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self.temp.cleanup()
        self.data_temp.cleanup()

    def pump_until(self, predicate, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate(): return
            time.sleep(0.01)
        self.assertTrue(predicate(), 'UI event loop did not reach expected state')

    def test_format_double_click_opens_current_file_externally(self):
        w = self.window
        with patch.object(main.QDesktopServices, "openUrl", return_value=True) as open_url:
            QTest.mouseDClick(w.files.group.button(0), Qt.MouseButton.LeftButton)
            self.app.processEvents()

        self.assertEqual(open_url.call_count, 1)
        opened_path = Path(open_url.call_args.args[0].toLocalFile())
        self.assertEqual(opened_path, self.image_path)

    def test_sidebar_width_and_sliding_nav_indicator_state(self):
        w = self.window
        self.assertTrue(w.main_splitter.handleWidth() >= 8)
        with patch.object(w.sidebar, "width", return_value=340):
            w._remember_sidebar_width(340, 0)
        self.assertEqual(int(w.prefs.value("sidebarWidth")), 340)
        self.assertEqual(w._preferred_sidebar_width(), 340)

        w.mode.setCurrentIndex(1)
        self.app.processEvents()
        w.nav_indicator.sync_to_checked(animate=False)
        checked = w.nav_buttons[1]
        self.assertTrue(w.nav_indicator.isVisible())
        self.assertEqual(w.nav_indicator.y(), w.nav_indicator.target_pos(checked).y())

    def test_person_popup_search_and_face_overlay_hit_test(self):
        w = self.window
        key = main.normalized_path(self.image_path)
        w.face_names_by_path = {key: ["林小满"]}
        w.search.setText("林小满")
        self.pump_until(lambda: w.visible_rows == [0], 2)

        w.person_popup.set_groups([(1, "林小满", 3)])
        self.assertEqual(w.person_popup.list.count(), 1)
        w.filter_by_person_name("林小满")
        self.assertEqual(w.search.text(), "林小满")
        self.assertEqual(w.mode.currentIndex(), 0)

        w.mode.setCurrentIndex(0)
        w.resize(1400, 900)
        self.app.processEvents()
        w.face_overlay.set_faces(
            [{"face_id": 42, "group_id": 1, "name": "", "bbox": (100, 100, 160, 160)}],
            1200,
            800,
        )
        self.assertTrue(w.face_overlay.isVisible())
        rect = w.face_overlay.face_rect((100 / 1200, 100 / 800, 160 / 1200, 160 / 800))
        self.assertEqual(w.face_overlay.face_at(rect.center().toPoint()), 42)
        self.assertIsNone(w.face_overlay.face_at(rect.topLeft().toPoint() - QPoint(30, 30)))

        w.open_people_workspace()
        self.assertEqual(w.mode.currentIndex(), 2)
        self.assertEqual(w.workspace_stack.currentIndex(), 1)

    def test_gallery_double_click_does_not_open_fullscreen(self):
        w = self.window
        with patch.object(w, "fullscreen") as fullscreen:
            QTest.mouseDClick(w.preview, Qt.MouseButton.LeftButton)
            w.cards_view.itemDoubleClicked.emit(w.cards_view.item(0))
            self.app.processEvents()
        fullscreen.assert_not_called()

    def test_library_click_clears_only_lone_person_filter(self):
        w = self.window
        key = main.normalized_path(self.image_path)
        w.face_names_by_path = {key: ["林小满"]}

        w.filter_by_person_name("林小满")
        self.assertEqual(w.visible_rows, [0])
        w.nav_buttons[0].click()
        self.assertEqual(w.search.text(), "")
        self.assertIsNone(w.active_person_filter)
        self.assertEqual(w.visible_rows, [0])

        w.filter_by_person_name("林小满")
        w.set_mark_filter_option('reject', 'include')  # 废弃筛选；存在人物之外的条件
        w.nav_buttons[0].click()
        self.assertEqual(w.search.text(), "林小满")
        self.assertEqual(w.active_person_filter, "林小满")
        self.assertEqual(w.filter_option_modes['reject'], 'include')
        self.assertTrue(w._can_clear_person_filter_from_library() is False)

        w.clear_mark_filters()
        with patch.object(w.folder_scope, "currentData", return_value="folder-key"):
            self.assertFalse(w._can_clear_person_filter_from_library())
            w.nav_buttons[0].click()
        self.assertEqual(w.search.text(), "林小满")
        self.assertEqual(w.active_person_filter, "林小满")

        w.search.setText("林小满 风景")
        self.assertIsNone(w.active_person_filter)
        w.nav_buttons[0].click()
        self.assertEqual(w.search.text(), "林小满 风景")

    def test_portrait_face_box_uses_centered_preview_image_geometry(self):
        overlay = main.FaceBoxOverlay()
        overlay.resize(900, 600)
        overlay.set_faces([], 3024, 4032)

        rect = overlay.face_rect((0.4, 0.4, 0.2, 0.2))
        self.assertAlmostEqual(rect.center().x(), 450.0, delta=1.0)
        self.assertAlmostEqual(rect.center().y(), 300.0, delta=1.0)
        self.assertAlmostEqual(rect.width(), 90.0, delta=1.0)

        # EXIF orientation 6 maps sensor coordinates into the displayed portrait.
        self.assertEqual(
            main._orient_face_box((0, 0, 10, 20), 40, 30, 6),
            (10, 0, 20, 10),
        )

    def test_sidebar_name_assigns_selected_face_without_catalog_person_write(self):
        w = self.window
        key = main.normalized_path(self.image_path)
        w.current_face_path = key
        w.face_overlay.set_faces(
            [
                {"face_id": 42, "group_id": 1, "name": "", "bbox": (80, 80, 150, 150)},
                {"face_id": 43, "group_id": 2, "name": "", "bbox": (300, 80, 370, 150)},
            ],
            1200,
            800,
        )
        w.face_overlay.selected_face_id = 43
        w.person.setText("阿帅")
        with patch.object(w, "_run_face_worker") as run_worker:
            w.save_person()
        self.assertEqual(run_worker.call_count, 1)
        worker = run_worker.call_args.args[0]
        self.assertEqual(worker.action, "label")
        self.assertEqual(worker.payload, {"face_id": 43, "name": "阿帅"})

        w.face_overlay.selected_face_id = None
        w.person.setText("另一个人")
        with patch.object(w, "_run_face_worker") as run_worker:
            w.save_person()
            self.assertEqual(run_worker.call_count, 0)
            self.assertEqual(w.pending_face_name, "另一个人")
            w.face_overlay.facePicked.emit(42)
        self.assertEqual(run_worker.call_count, 1)
        worker = run_worker.call_args.args[0]
        self.assertEqual(worker.payload, {"face_id": 42, "name": "另一个人"})

    def test_face_button_reports_detection_progress_and_empty_result(self):
        w = self.window
        w.face_button.setChecked(False)
        self.app.processEvents()
        with patch.object(w, "_run_face_worker") as run_worker:
            w.face_button.setChecked(True)
            self.app.processEvents()
        self.assertEqual(run_worker.call_count, 1)
        self.assertIn("正在检测", w.statusBar().currentMessage())
        serial = run_worker.call_args.args[0].payload["serial"]

        w._face_worker_done("detect", {
            "serial": serial,
            "path": str(self.image_path),
            "faces": [],
            "width": 1200,
            "height": 800,
            "names": {},
        })
        self.assertIn("未检测到人脸", w.statusBar().currentMessage())
        self.assertEqual(w.face_overlay.faces, [])
        self.assertFalse(w.face_overlay._drag_start is not None)

    def test_face_precision_and_clothing_sliders_map_to_library_settings(self):
        w = self.window
        w.prefs.setValue("facePrecision", 100)
        w.prefs.setValue("clothingStrength", 100)
        strong = w.face_library_settings()
        self.assertAlmostEqual(strong["named_threshold"], 0.61)
        self.assertAlmostEqual(strong["unknown_threshold"], 0.65)
        self.assertAlmostEqual(strong["merge_threshold"], 0.64)
        self.assertAlmostEqual(strong["clothing_bonus"], 0.20)
        self.assertAlmostEqual(strong["clothing_match"], 0.75)

        w.prefs.setValue("facePrecision", 0)
        w.prefs.setValue("clothingStrength", 0)
        weak = w.face_library_settings()
        self.assertAlmostEqual(weak["named_threshold"], 0.43)
        self.assertAlmostEqual(weak["unknown_threshold"], 0.47)
        self.assertAlmostEqual(weak["merge_threshold"], 0.46)
        self.assertEqual(weak["clothing_bonus"], 0.0)
        self.assertAlmostEqual(weak["clothing_match"], 0.95)

    def test_manual_face_drag_uses_canonical_proxy_key(self):
        w = self.window
        w.current_face_request = str(self.image_path)
        w.current_face_meta = {
            "key": "same-stem.jpg",
            "source_path": str(self.root / "same-stem.jpg"),
            "width": 100,
            "height": 100,
            "raw_width": 100,
            "raw_height": 100,
            "orientation": 1,
        }
        with patch.object(w, "_run_face_worker") as run_worker:
            w.draw_manual_face(0.1, 0.2, 0.3, 0.4)
        worker = run_worker.call_args.args[0]
        self.assertEqual(worker.action, "manual")
        self.assertEqual(worker.payload["key"], "same-stem.jpg")
        self.assertEqual(worker.payload["box"], (10, 20, 30, 40))

    def test_manual_drag_on_rotated_preview_maps_to_original_pixels(self):
        w = self.window
        w.current_face_request = str(self.image_path)
        w.current_face_meta = {
            "key": "rotated.jpg",
            "source_path": str(self.root / "rotated.jpg"),
            "width": 30,
            "height": 40,
            "raw_width": 40,
            "raw_height": 30,
            "orientation": 6,
        }
        with patch.object(w, "_run_face_worker") as run_worker:
            w.draw_manual_face(0.1, 0.2, 0.3, 0.4)
        box = run_worker.call_args.args[0].payload["box"]
        self.assertEqual(tuple(round(v) for v in box), (8, 18, 16, 9))

    def test_manual_fallback_keeps_original_exif_pixel_space(self):
        w = self.window
        w.mode.setCurrentIndex(0)
        w.face_button.setChecked(True)
        w.cache[str(self.image_path)] = QImage(105, 140, QImage.Format.Format_RGB32)
        with patch.object(main, "read_image_orientation_size", return_value=(6, 4000, 3000, 3000, 4000)):
            self.assertTrue(w._enable_manual_face_fallback())
        meta = w.current_face_meta
        self.assertEqual((meta["width"], meta["height"]), (3000, 4000))
        self.assertEqual((meta["raw_width"], meta["raw_height"]), (4000, 3000))
        self.assertEqual(meta["orientation"], 6)

    def test_blank_face_name_deletes_face_box(self):
        w = self.window
        w.face_overlay.set_faces(
            [{"face_id": 77, "group_id": 1, "name": "林小满", "bbox": (80, 80, 150, 150)}],
            1200,
            800,
        )
        w.face_group_records = [(1, "林小满", 1)]
        with patch.object(main.FaceNameDialog, "get_name", return_value=("", True)), patch.object(
            w, "_run_face_worker"
        ) as run_worker:
            w.name_face(77)
        self.assertEqual(run_worker.call_count, 1)
        worker = run_worker.call_args.args[0]
        self.assertEqual(worker.action, "delete")
        self.assertEqual(worker.payload["face_id"], 77)

    def test_face_name_dialog_predicts_existing_groups_from_typed_text(self):
        dialog = main.FaceNameDialog(
            self.window,
            [("林小满", 3), ("阿帅", 1), ("林小满子", 5), ("小林", 2), ("Alice", 4), ("alicia", 2)],
            "",
        )
        dialog.show()
        self.app.processEvents()
        dialog.combo.lineEdit().setText("小")
        dialog.combo.lineEdit().textEdited.emit("小")
        self.app.processEvents()
        self.assertEqual(
            dialog.combo.visible_predictions(), ["小林", "林小满", "林小满子"]
        )
        self.assertTrue(dialog.combo.popup_visible())
        dialog.combo._completer.activated.emit("林小满")
        self.app.processEvents()
        self.assertEqual(dialog.name(), "林小满")
        self.assertFalse(dialog.combo.popup_visible())
        self.assertIn("已有分组", dialog.hint.text())

        dialog.combo.lineEdit().setText("LI")
        dialog.combo.lineEdit().textEdited.emit("LI")
        self.app.processEvents()
        self.assertEqual(dialog.combo.visible_predictions(), ["Alice", "alicia"])

        dialog.combo.setEditText("")
        dialog.combo.showPopup()
        self.app.processEvents()
        self.assertEqual(
            dialog.combo.visible_predictions(),
            ["林小满", "阿帅", "林小满子", "小林", "Alice", "alicia"],
        )
        self.assertTrue(dialog.combo.popup_visible())
        dialog.done(0)
        self.app.processEvents()

    def test_name_face_dialog_receives_group_choices_and_assigns_choice(self):
        w = self.window
        w.face_overlay.set_faces(
            [{"face_id": 77, "group_id": 1, "name": "", "bbox": (80, 80, 150, 150)}],
            1200,
            800,
        )
        w.face_group_records = [(1, "林小满", 3), (2, "阿帅", 1)]
        with patch.object(
            main.FaceNameDialog, "get_name", return_value=("林小满", True)
        ) as pick, patch.object(w, "_run_face_worker") as run_worker:
            w.name_face(77)
        self.assertEqual(pick.call_args.args[1], [("林小满", 3), ("阿帅", 1)])
        self.assertEqual(pick.call_args.kwargs.get("current_name"), "")
        worker = run_worker.call_args.args[0]
        self.assertEqual(worker.action, "label")
        self.assertEqual(worker.payload, {"face_id": 77, "name": "林小满"})

    def test_face_name_dropdown_filters_while_typing_and_selects_by_keyboard(self):
        dialog = main.FaceNameDialog(
            self.window, [("林小满", 1), ("Alice", 2), ("Alicia", 1)], ""
        )
        dialog.show()
        dialog.activateWindow()
        edit = dialog.combo.lineEdit()
        edit.setFocus()
        self.app.processEvents()
        QTest.keyClicks(edit, "li")
        self.app.processEvents()
        self.assertTrue(dialog.combo.popup_visible())
        self.assertEqual(dialog.combo.visible_predictions(), ["Alice", "Alicia"])
        QTest.keyClick(edit, Qt.Key.Key_Down)
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(dialog.name(), "Alice")
        self.assertFalse(dialog.combo.popup_visible())
        self.assertTrue(dialog.isVisible())
        dialog.done(0)
        self.app.processEvents()

    def test_delete_payload_removes_only_target_box(self):
        w = self.window
        key = main.normalized_path(self.image_path)
        w.current_face_path = key
        w.face_overlay.set_faces(
            [
                {"face_id": 77, "group_id": 1, "name": "林小满", "bbox": (80, 80, 150, 150)},
                {"face_id": 78, "group_id": 2, "name": "阿帅", "bbox": (300, 80, 370, 150)},
            ],
            1200,
            800,
        )
        w.face_overlay.selected_face_id = 77
        w._face_worker_done("delete", {
            "path": str(self.image_path),
            "deleted_face_id": 77,
            "faces": [
                {"face_id": 78, "group_id": 2, "name": "阿帅", "bbox": (300, 80, 370, 150)},
            ],
            "width": 1200,
            "height": 800,
            "names": {},
            "groups": [(2, "阿帅", 1)],
        })
        self.assertEqual([face["face_id"] for face in w.face_overlay.faces], [78])
        self.assertIsNone(w.face_overlay.selected_face_id)
        self.assertEqual(w.person.text(), "阿帅")

    def test_detection_failure_keeps_manual_drag_overlay(self):
        w = self.window
        w.mode.setCurrentIndex(0)
        w.face_button.setChecked(True)
        w.pending_face_name = "林小满"
        w.current_face_meta = {"key": "old"}

        w._face_worker_failed("detect", "model unavailable")

        self.assertEqual(w.current_face_path, main.normalized_path(self.image_path))
        self.assertEqual(w.current_face_meta["key"], self.image_path.name)
        self.assertEqual((w.current_face_meta["width"], w.current_face_meta["height"]), (1200, 800))
        self.assertEqual(w.pending_face_name, "林小满")
        self.assertTrue(w.face_overlay.isVisible())
        self.assertIn("拖拽框选", w.statusBar().currentMessage())

    def test_status_messages_show_animated_stacked_toasts(self):
        w = self.window
        w.resize(1400, 900)
        for card in list(w.toast.cards()):
            w.toast._dismiss(card, animated=False)
        w.statusBar().showMessage("第一条通知", 4000)
        self.app.processEvents()
        first = w.toast.cards()[0]
        QTest.qWait(280)

        w.statusBar().showMessage("第二条通知", 4000)
        self.app.processEvents()
        second = w.toast.cards()[-1]
        QTest.qWait(280)

        self.assertEqual([c.full_text for c in w.toast.cards()], ["第一条通知", "第二条通知"])
        self.assertLess(first.y(), second.y())
        self.assertEqual(second.y() + second.height(), w.toast._anchor_bottom_y())
        self.assertEqual(first.y() + first.height() + w.toast.GAP, second.y())
        for card in (first, second):
            self.assertGreaterEqual(card.height(), main.ToastCard.MIN_HEIGHT)
            self.assertLess(abs(card.geometry().center().x() - w.central.width() / 2), 2)

        w.toast._dismiss(first)
        QTest.qWait(240)
        self.assertEqual(w.toast.cards(), [second])

    def test_duplicate_status_toast_resets_instead_of_stacking(self):
        w = self.window
        for card in list(w.toast.cards()):
            w.toast._dismiss(card, animated=False)
        w.show_toast("重复进度")
        w.show_toast("重复进度")
        self.app.processEvents()
        self.assertEqual(len(w.toast.cards()), 1)

    def test_long_toast_uses_at_most_two_lines(self):
        w = self.window
        for card in list(w.toast.cards()):
            w.toast._dismiss(card, animated=False)
        w.show_toast("这是一条很长的通知内容。" * 12)
        self.app.processEvents()
        card = w.toast.cards()[0]
        self.assertEqual(card.width(), main.ToastCard.MAX_WIDTH)
        two_line_height = (
            card.fontMetrics().lineSpacing() * 2
            + main.ToastCard.V_INSET
            + main.ToastCard.TEXT_SAFETY
        )
        self.assertLessEqual(card.height(), two_line_height + 2)
        self.assertGreaterEqual(card.contentsRect().height(), card.fontMetrics().lineSpacing() * 2)
        self.assertTrue(card.wordWrap())
        self.assertIn("…", card.text())

    def test_single_line_toast_is_not_clipped_by_padding_or_border(self):
        w = self.window
        for card in list(w.toast.cards()):
            w.toast._dismiss(card, animated=False)
        text = "通知" * 18
        w.show_toast(text)
        self.app.processEvents()
        card = w.toast.cards()[0]
        self.assertFalse(card.wordWrap())
        self.assertEqual(card.text(), text)
        self.assertLessEqual(
            card.fontMetrics().horizontalAdvance(card.text()), card.contentsRect().width()
        )
        self.assertGreaterEqual(card.contentsRect().height(), card.fontMetrics().height())

    def test_toast_anchor_sits_above_filmstrip(self):
        w = self.window
        w.resize(1400, 900)
        w.mode.setCurrentIndex(0)
        w.film_area.show()
        w.filmstrip_frame.show()
        self.app.processEvents()
        bottom_y = w.toast._anchor_bottom_y()
        film_top = w.film_area.mapTo(w.central, QPoint(0, 0)).y()
        self.assertLessEqual(bottom_y, film_top - 8)

    def test_settings_shows_application_version(self):
        dialog = main.SettingsDialog(self.window)
        self.assertEqual(dialog.version_value.text(), f"v{main.APP_VERSION}")
        self.assertEqual(dialog.author_value.text(), main.APP_AUTHOR)
        self.assertEqual(dialog.license_value.text(), main.APP_LICENSE)
        body = main.AboutDialog._body(False)
        for term in ("GPL-3.0", "det_10g.onnx", "w600k_r50.onnx", "LocalFrameData", "非商业研究"):
            self.assertIn(term, body)
        about = main.AboutDialog(self.window)
        self.assertEqual(about.windowTitle(), "关于 LocalFrame")
        with patch.object(main.AboutDialog, "exec", return_value=0) as showed:
            dialog.about_button.click()
            self.assertTrue(showed.called)

    def test_drop_update_zip_event_routes_to_update_handler(self):
        from PySide6.QtCore import QMimeData, QUrl, QPointF
        from PySide6.QtGui import QDropEvent
        package = Path(self.temp.name) / 'LocalFrame-update.zip'
        mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(package))])
        event = QDropEvent(QPointF(8, 8), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        calls = []
        with patch.object(self.window, 'start_update_from_zip', side_effect=lambda p: calls.append(p)):
            self.assertTrue(self.window.eventFilter(self.window, event))
            self.pump_until(lambda: bool(calls), 2)
        self.assertEqual(calls, [package])

    def test_drop_update_zip_stages_preserving_data_and_requests_restart(self):
        import json, zipfile
        from PySide6.QtWidgets import QMessageBox
        package = Path(self.temp.name) / 'LocalFrame-update.zip'
        with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('LocalFrame.exe', b'new-exe')
            zf.writestr('_internal/runtime.txt', b'new-runtime')
            zf.writestr('update.json', json.dumps({'app':'LocalFrame','version':main.APP_VERSION,'author':'TragicMars'}))
        target = Path(self.temp.name) / 'target'
        target.mkdir()
        (target / 'LocalFrame.exe').write_bytes(b'old-exe')
        data = target / 'LocalFrameData' / 'preferences.ini'
        data.parent.mkdir()
        data.write_text('keep', encoding='utf-8')
        calls = []
        with patch.object(main.sys, 'frozen', True, create=True), \
                patch.object(main.updater, 'application_dir', return_value=target), \
                patch.object(main.updater, 'launch_update_helper', side_effect=lambda *a, **k: calls.append(a)), \
                patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(self.window.start_update_from_zip(package))
            dialog = self.window._update_progress
            self.assertIsInstance(dialog, main.UpdateProgressDialog)
            self.pump_until(lambda: bool(calls), 5)
            self.pump_until(lambda: self.window._update_progress is None, 3)
        self.assertEqual(dialog.progress.value(), 100)
        self.assertEqual(len(calls), 1)
        staged, called_target, pid = calls[0]
        self.assertTrue(staged.stage_dir.is_dir())
        self.assertEqual((staged.stage_dir / 'LocalFrame.exe').read_bytes(), b'new-exe')
        self.assertEqual(called_target, target)
        self.assertEqual(pid, os.getpid())
        self.assertEqual(data.read_text(encoding='utf-8'), 'keep')

    def test_drop_update_rejects_unversioned_and_older_packages(self):
        from PySide6.QtWidgets import QMessageBox
        package = Path(self.temp.name) / 'LocalFrame.zip'
        package.write_bytes(b'placeholder')
        target = Path(self.temp.name) / 'target'
        target.mkdir()
        (target / 'LocalFrame.exe').write_bytes(b'old-exe')
        for version in ('未知版本', '1.0.2'):
            info = main.updater.UpdateInfo(package, '', version, 'TragicMars', 2, 10)
            with patch.object(main.sys, 'frozen', True, create=True), \
                    patch.object(main.updater, 'application_dir', return_value=target), \
                    patch.object(main.updater, 'inspect_update_package', return_value=info), \
                    patch.object(QMessageBox, 'warning') as warn:
                self.assertFalse(self.window.start_update_from_zip(package))
                self.assertTrue(warn.called)
                self.assertIn(main.APP_VERSION, warn.call_args.args[2])
        self.assertIsNone(self.window._update_progress)

    def test_person_group_lock_button_has_fixed_room(self):
        from PySide6.QtWidgets import QListWidget, QListWidgetItem
        from PySide6.QtCore import QSize
        row = main.PersonGroupRow(7, "很长的人物分组名称用于验证省略和锁定按钮不被挤压", True)
        holder = QListWidget(); holder.setObjectName("groupList")
        holder.setStyleSheet(main.build_style())
        holder.setSpacing(2); holder.resize(250, 180)
        item = QListWidgetItem(); item.setSizeHint(QSize(120, main.PeopleView.GROUP_CARD_HEIGHT)); holder.addItem(item)
        holder.setItemWidget(item, row); holder.show()
        self.app.processEvents()
        self.assertEqual(row.lock_button.width(), 64)
        self.assertEqual(row.lock_button.height(), 30)
        self.assertEqual(row.lock_button.text(), "已锁")
        self.assertEqual(row.label.minimumWidth(), 0)
        self.assertGreaterEqual(row.geometry().height(), row.lock_button.height())
        self.assertGreaterEqual(
            row.lock_button.width(),
            row.lock_button.fontMetrics().horizontalAdvance("已锁") + 8,
        )
        holder.close()

    def test_raw_preview_and_face_detection_use_same_stem_jpg(self):
        w = self.window
        raw_path = self.root / "camera.cr3"
        jpg_path = self.root / "camera.jpg"
        raw_path.write_bytes(b"raw placeholder")
        proxy = QImage(80, 60, QImage.Format.Format_RGB32)
        proxy.fill(QColor("#336699"))
        self.assertTrue(proxy.save(str(jpg_path), "JPG"))

        with patch.object(w, "_run_preview_worker") as run_preview:
            w.load_preview(str(raw_path))
        preview_worker = run_preview.call_args.args[0]
        self.assertEqual(Path(preview_worker.path), jpg_path)

        jpg_key = face_groups.FaceLibrary.relative_key(w.root, jpg_path)
        with face_groups.FaceLibrary(w.root) as library:
            face_id = library.add_manual_face(jpg_key, jpg_path, (12, 10, 24, 28))
            library.label_face_and_match(face_id, "林小满")

        for requested_path in (raw_path, jpg_path):
            worker = main.FaceLibraryWorker(w.root, "detect", {"path": str(requested_path)})
            payloads = []
            worker.done.connect(lambda _action, payload: payloads.append(payload))
            with patch.object(face_groups, "FaceEngine") as engine:
                engine.return_value.detect.return_value = []
                worker.run()

            self.assertEqual(len(payloads), 1)
            self.assertEqual(Path(payloads[0]["path"]), requested_path)
            self.assertEqual(Path(payloads[0]["source_path"]), jpg_path)
            self.assertEqual(payloads[0]["key"], jpg_key)
            self.assertEqual(len(payloads[0]["faces"]), 1)
            self.assertEqual(payloads[0]["faces"][0]["name"], "林小满")
            engine.return_value.detect.assert_not_called()

    def test_folder_tree_has_fixed_five_row_height_and_local_wheel(self):
        w = self.window
        row_height = max(34, w.folder_scope.fontMetrics().height() + 16)
        expected_height = int(row_height * 5 + 4)
        self.assertEqual(w.folder_scope.minimumHeight(), expected_height)
        self.assertEqual(w.folder_scope.maximumHeight(), expected_height)

        event = QWheelEvent(
            QPointF(12, 12), QPointF(12, 12), QPoint(0, 0), QPoint(0, -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False,
        )
        w.folder_scope.wheelEvent(event)
        self.assertTrue(event.isAccepted())

    def test_rating_filter_hover_menu_and_option_include_exclude(self):
        w = self.window
        w.filter_button.click()
        self.assertTrue(w.filter_popover.isVisible())
        self.app.processEvents()

        QApplication.sendEvent(w.filter_rating_buttons[2], QEvent(QEvent.Type.Enter))
        self.app.processEvents()
        self.assertEqual(w.filter_star_threshold, 3)
        self.assertTrue(w.filter_star_flyout.isVisibleTo(w.filter_popover))
        self.assertGreater(w.filter_popover.width(), main.FILTER_PANEL_WIDTH)
        right_of_stars = max(button.geometry().right() for button in w.filter_rating_buttons)
        self.assertGreaterEqual(w.filter_star_flyout.geometry().left(), right_of_stars)
        self.assertIn("≥ 3 星", w.filter_star_include_button.text())
        self.assertIn("≥ 3 星", w.filter_star_exclude_button.text())

        # Selecting >= 3 stars hides the unrated test photo; the button becomes active.
        w.filter_star_include_button.click()
        self.app.processEvents()
        self.assertEqual((w.filter_rating, w.filter_rating_mode), (3, 'include'))
        self.assertEqual(w.visible_rows, [])
        self.assertEqual(w.filter_button.property('active'), 'true')
        self.assertFalse(w.filter_star_flyout.isVisible())
        self.assertIn("选择：≥ 3 星", w.filter_rating_summary.text())

        w.set_rating_filter(3, 'exclude')
        self.assertTrue(w._matches_mark_filter(SimpleNamespace(rating=2, flag='', person=''), w._mark_filter_signature()))
        self.assertFalse(w._matches_mark_filter(SimpleNamespace(rating=3, flag='', person=''), w._mark_filter_signature()))
        self.assertTrue(w._matches_mark_filter(SimpleNamespace(rating=0, flag='', person=''), w._mark_filter_signature()))
        w.clear_mark_filters()
        self.assertEqual(w.visible_rows, [0])

        # Include / exclude are independent toggle states per option.
        w.filter_option_buttons[('keep', 'include')].click()
        self.assertEqual(w.filter_option_modes['keep'], 'include')
        w.filter_option_buttons[('keep', 'exclude')].click()
        self.assertEqual(w.filter_option_modes['keep'], 'exclude')
        self.assertFalse(w.filter_option_buttons[('keep', 'include')].isChecked())
        self.assertTrue(w.filter_option_buttons[('keep', 'exclude')].isChecked())
        w.filter_option_buttons[('keep', 'exclude')].click()
        self.assertIsNone(w.filter_option_modes['keep'])

        state = SimpleNamespace(rating=3, flag='keep', person='')
        w.set_mark_filter_option('keep', 'include')
        w.set_rating_filter(4, 'exclude')
        self.assertTrue(w._matches_mark_filter(state, w._mark_filter_signature()))
        self.assertEqual(w._mark_filter_signature(), (4, 'exclude', (('keep', 'include'),)))
        w.search.setText('landscape')
        w.reset_filters()
        self.assertEqual(w.search.text(), '')
        self.assertEqual(w.filter_rating, 0)
        self.assertEqual(w.filter_option_modes, {'keep': None, 'reject': None, 'unmarked': None})
        self.assertEqual(w.filter_button.property('active'), 'false')

    def test_workbench_star_flags_fit_layout_and_settings(self):
        w = self.window
        w.resize(1400, 900)
        self.app.processEvents()
        self.assertEqual(len(w.rating_buttons), 5)
        self.assertGreater(w.preview.width(), w.preview.height())
        self.assertEqual(w.files.count(), 1)
        self.assertEqual(w.files.count(), 1)
        self.assertEqual([w.files.group.button(i).text() for i in range(w.files.count())], ['PNG'])
        self.assertFalse(hasattr(w, 'meta'))
        self.assertTrue(w.filter_button.isVisibleTo(w.media_overlay))
        self.assertFalse(w.filter_popover.isVisible())
        w.filter_button.click()
        self.assertTrue(w.filter_popover.isVisible())
        self.assertIs(w.search.parentWidget(), w.filter_popover)
        w.search.setText('landscape')
        self.assertEqual(w.filter_button.property('active'), 'true')
        w.search.clear()
        w.clear_mark_filters()
        self.assertEqual(w.filter_button.property('active'), 'false')
        w.filter_popover.hide()
        self.assertEqual(w.preview.styleSheet().split("background: ",1)[1].split(";",1)[0], main.window_color(w._dark_theme))
        w.rating_buttons[2].click()
        self.assertEqual(w.catalog.get_state(w.cards[0]).rating, 3)
        w.rating_buttons[2].click()
        self.assertEqual(w.catalog.get_state(w.cards[0]).rating, 0)
        w.keep_button.click()
        self.assertEqual(w.catalog.get_state(w.cards[0]).flag, 'keep')
        w.keep_button.click()
        self.assertEqual(w.catalog.get_state(w.cards[0]).flag, '')
        w.fit_button.click()
        self.assertEqual(w.prefs.value('fitMode'), 'fill')
        self.assertEqual(self.app.applicationVersion(), '1.0.0')
        self.assertEqual(w.preview.pixmap().size(), w.preview.contentsRect().size())
        w.mode.setCurrentIndex(1)
        self.assertTrue(w.preview_panel.isHidden())
        w.mode.setCurrentIndex(0)
        self.assertFalse(w.preview_panel.isHidden())
        dialog = main.SettingsDialog(w)
        self.assertEqual((dialog.theme.count(), dialog.motion.count(), dialog.shortcut.count()), (3, 3, 2))
        dialog.theme.setCurrentIndex(2)
        self.assertEqual(w.prefs.value('theme'), 'dark')
        dialog.motion.setCurrentIndex(1)
        self.assertEqual(w.prefs.value('motion'), 'reduced')
        dialog.language.setCurrentIndex(1)
        self.assertEqual(w.language, 'en')
        dialog.thumb.setValue(128)
        self.assertEqual(int(w.prefs.value('thumbnail')), 128)
        self.app.processEvents()
        out = Path(__file__).resolve().parent / '.out'
        out.mkdir(exist_ok=True)
        self.assertTrue(w.grab().save(str(out / 'localframe-ui-smoke.png')))
        from PIL import Image
        portrait_path=self.root / 'portrait.png'
        image=QImage(640,960,QImage.Format.Format_RGB32); image.fill(QColor('#e3c7b2')); self.assertTrue(image.save(str(portrait_path)))
        portrait=main.PreviewWorker(portrait_path); portrait.done.connect(lambda p,data,error: w.preview_ready(p,data,error,w.preview,None,w.preview_generation)); portrait.start(); self.pump_until(lambda: str(portrait_path) in w.cache,5); portrait.wait()
        w.show_pix(w.preview,w.cache[str(portrait_path)])
        self.assertLessEqual(w.preview.pixmap().height(),w.preview.height())
        dialog.close()

    def test_sidebar_header_palette_and_reference_slider_style(self):
        w=self.window
        self.assertTrue(w.sidebar.isAncestorOf(w.path_label))
        self.assertTrue(w.sidebar.isAncestorOf(w.choose_button))
        self.assertTrue(w.sidebar.isAncestorOf(w.scan_button))
        self.assertTrue(w.sidebar.isAncestorOf(w.settings_button))
        self.assertTrue(w.side_scroll.isAncestorOf(w.navtitle))
        self.assertLess(w.sidebar.width(),w.width()//3)
        sidebar_geometry=w.sidebar.geometry(); w.side_scroll.verticalScrollBar().setValue(w.side_scroll.verticalScrollBar().maximum()); self.app.processEvents()
        self.assertEqual(w.sidebar.geometry(),sidebar_geometry)
        w.side_scroll.verticalScrollBar().setValue(w.side_scroll.verticalScrollBar().minimum())
        dialog=main.SettingsDialog(w)
        self.assertEqual(len(dialog.accent_swatches),12)
        self.assertEqual(dialog.hue.minimum(),-180)
        dialog.accent_swatches[2].click()
        self.assertEqual(dialog.accent_base,"#1b9b91")
        dialog.hue.setValue(24)
        dialog.saturation.setValue(83)
        dialog.lightness.setValue(41)
        expected=main.adjusted_accent_color("#1b9b91",24,83,41).name()
        self.assertEqual(w.prefs.value("accent"),expected)
        self.assertEqual(dialog.accent_hex.text(),expected.upper())
        self.assertIn("QSlider::handle:horizontal { width: 18px",main.build_style())
        self.assertIn("background: #ffffff",main.build_style())
        dialog.close()

    def test_folder_scopes_intersect_and_restore(self):
        w = self.window
        left = self.root / "west" / "day" / "selects"
        right = self.root / "east" / "day" / "selects"
        nested = left / "detail"
        for directory in (left, right, nested):
            directory.mkdir(parents=True)
            (directory / "landscape.png").write_bytes(self.image_path.read_bytes())
        (left / "portrait.png").write_bytes(self.image_path.read_bytes())

        def rescan():
            old = w.cards
            w.scan()
            self.pump_until(lambda: w.cards is not old and w.scan_worker is None, 5)

        def visible():
            return [card for i,card in enumerate(w.cards) if not w.cards_view.item(i).isHidden()]

        def choose(directory):
            idx = w.folder_scope.findData(main.normalized_path(directory))
            self.assertGreater(idx, 0)
            w.folder_scope.setCurrentIndex(idx)

        rescan()
        self.assertEqual(w.folder_scope.count(), 5)
        self.assertEqual(w.folder_scope.item(0).text(0), "全部文件夹 (5)")
        self.assertEqual(visible(), w.cards)
        self.assertEqual(len(w.cards), 5)
        choose(self.root)
        self.assertEqual(w.folder_scope.currentText(), f"{self.root.name} (5)")
        self.assertEqual(visible(), w.cards)
        choose(nested)
        self.assertEqual(w.folder_scope.currentText(), "detail (1)")
        self.assertEqual([c.directory for c in visible()], [nested])
        choose(left)
        self.assertEqual(w.folder_scope.currentText(), "selects (3)")
        self.assertIn("west", w.folder_scope.currentItem().toolTip())
        self.assertEqual(sorted((c.directory for c in visible()), key=str),
                         sorted((left, left, nested), key=str))
        w.search.setText("landscape")
        w.set_flag("keep")
        w.set_mark_filter_option('keep', 'include')
        self.assertEqual(len(visible()), 1)
        kept = visible()[0]
        self.assertIn(kept.directory, (left, nested))
        choose(right)
        self.assertEqual(w.folder_scope.currentText(), "selects (1)")
        self.assertIn("east", w.folder_scope.currentItem().toolTip())
        self.assertEqual((w.search.text(), w.filter_option_modes['keep']), ("landscape", "include"))
        self.assertFalse(visible()); self.assertIsNone(w.current_card())
        self.assertEqual(w.cards_view.currentRow(), -1)
        self.assertTrue(w.preview.text()); self.assertFalse(w.preview.property("hasImage"))
        choose(left)
        self.assertEqual(w.current_card().directory, kept.directory)
        rescan()
        self.assertEqual(w.folder_scope.currentData(), main.normalized_path(left))
        self.assertEqual(visible(), [kept])

        w.close(); self.app.processEvents()
        with patch.object(main, "QSettings", return_value=QSettings(str(self.ini), QSettings.Format.IniFormat)):
            w = self.window = main.MainWindow()
        w.root = self.root
        rescan()
        self.assertEqual(w.folder_scope.currentData(), main.normalized_path(left))
        self.assertEqual(sorted((c.directory for c in visible()), key=str),
                         sorted((left, left, nested), key=str))
        w.root = nested; rescan()
        self.assertEqual(w.folder_scope.currentIndex(), 0)
        w.root = self.root; rescan()
        self.assertEqual(w.folder_scope.currentData(), main.normalized_path(left))
        self.pump_until(lambda: not w.workers and not w.thumb_busy, 5)
        for path in left.glob("*.png"): path.unlink()
        rescan()
        self.assertEqual(w.folder_scope.currentData(), main.normalized_path(left))
        self.assertEqual([c.directory for c in visible()], [nested])

    def test_parent_folder_scope_includes_all_subfolders_and_restores(self):
        w = self.window
        trip = self.root / "20261002"
        cold = trip / "冷空气"
        night = trip / "寒夜照"
        mars = night / "火星"
        for directory, name in ((cold, "cold.png"), (night, "night.png"), (mars, "mars.png")):
            directory.mkdir(parents=True, exist_ok=True)
            (directory / name).write_bytes(self.image_path.read_bytes())

        def rescan():
            old = w.cards
            w.scan()
            self.pump_until(lambda: w.cards is not old and w.scan_worker is None, 5)

        def visible():
            return [card for i, card in enumerate(w.cards) if not w.cards_view.item(i).isHidden()]

        rescan()
        trip_item = w.folder_scope._items[main.normalized_path(trip)]
        self.assertTrue(trip_item.flags() & Qt.ItemFlag.ItemIsSelectable)
        self.assertTrue(trip_item.text(0).startswith("20261002 (3)"))
        self.assertTrue(w.folder_scope.select_path(main.normalized_path(trip)))
        self.app.processEvents()
        self.assertEqual(w.folder_scope.currentData(), main.normalized_path(trip))
        self.assertEqual({c.directory for c in visible()}, {cold, night, mars})

        rescan()
        self.assertEqual(w.folder_scope.currentData(), main.normalized_path(trip))
        self.assertEqual({c.directory for c in visible()}, {cold, night, mars})

        w.close(); self.app.processEvents()
        with patch.object(main, "QSettings", return_value=QSettings(str(self.ini), QSettings.Format.IniFormat)):
            w = self.window = main.MainWindow()
        w.root = self.root
        rescan()
        self.assertEqual(w.folder_scope.currentData(), main.normalized_path(trip))
        self.assertEqual({c.directory for c in visible()}, {cold, night, mars})

        self.assertTrue(w.folder_scope.select_path(main.normalized_path(night)))
        self.app.processEvents()
        self.assertEqual({c.directory for c in visible()}, {night, mars})

    def test_settings_transaction(self):
        w = self.window
        baseline = self.ini.read_bytes()
        d = main.SettingsDialog(w)
        d.show()
        d.theme.setCurrentIndex(2)
        self.assertIn("立即预览",d.note.text())
        d.motion.setCurrentIndex(2)
        d.language.setCurrentIndex(1)
        d.shortcut.setCurrentIndex(1)
        d.fit.setCurrentIndex(1)
        d.thumb.setValue(128)
        d.glass.setValue(73)
        d.auto.setChecked(False)
        d.accent_swatches[3].click()
        d.hue.setValue(18)
        d.saturation.setValue(66)
        d.lightness.setValue(48)
        accent = main.adjusted_accent_color("#39a66b",18,66,48).name()
        expected = dict(theme="dark", motion="off", language="en", shortcuts="lightroom",
                        fitMode="fill", thumbnail=128, glass=73, autoScan=False,
                        accentBase="#39a66b", accentHue=18, accentSaturation=66,
                        accentLightness=48, accent=accent)
        self.app.processEvents()
        self.assertEqual((w._dark_theme, w.language, w.fit_button.isChecked(), w._accent),
                         (True, "en", True, accent))
        for key, value in expected.items():
            self.assertEqual(w.prefs.value(key), value, key)
        self.assertEqual(self.ini.read_bytes(), baseline)
        d.apply_button.click()
        self.assertEqual(d.note.text(),"Applied. Your preferences are saved.")
        self.assertTrue(d.isVisible())
        applied = self.ini.read_bytes()
        self.assertNotEqual(applied, baseline)
        persisted = QSettings(str(self.ini), QSettings.Format.IniFormat)
        for key, value in expected.items():
            self.assertEqual(persisted.value(key, type=type(value)), value, key)
        # Cancel after Apply, then reopen and dismiss via Esc and title-bar close.
        for action in ("cancel", "esc", "close"):
            with self.subTest(action=action):
                if action != "cancel":
                    d = main.SettingsDialog(w)
                    d.show()
                d.theme.setCurrentIndex(1)
                d.accent_swatches[1].click()
                d.language.setCurrentIndex(0)
                self.assertFalse(w._dark_theme)
                if action == "cancel":
                    d.cancel_button.click()
                elif action == "esc":
                    QTest.keyClick(d, Qt.Key.Key_Escape)
                else:
                    d.close()
                self.assertFalse(d.isVisible())
                self.assertEqual((w._dark_theme, w.language, w._accent), (True, "en", accent))
                self.assertEqual(self.ini.read_bytes(), applied)

    def test_organize_people_opens_folder_picker_and_uses_selected_destination(self):
        w = self.window
        key = main.normalized_path(self.image_path)
        w.face_names_by_path = {key: ["张三"]}
        destination = Path(self.temp.name) / "chosen"
        destination.mkdir()
        captured = {}

        def fake_start(kind, *args, **kwargs):
            captured["kind"] = kind
            captured["plan"] = args[0]

        shown_dialogs = []

        def fake_exec(dialog):
            shown_dialogs.append(dialog)
            return 0

        def click_move(*_args):
            for button in shown_dialogs[-1].buttons():
                if button.text() == "开始移动":
                    return button
            return None

        with patch.object(main.QFileDialog, "getExistingDirectory", return_value=str(destination)) as picker, \
                patch.object(main.QMessageBox, "exec", fake_exec), \
                patch.object(main.QMessageBox, "clickedButton", autospec=True, side_effect=click_move), \
                patch.object(w, "_resolve_folder_conflicts", return_value=True), \
                patch.object(w.people, "start", side_effect=fake_start), \
                patch.object(w.people, "worker", None):
            w.organize_people_folders()

        picker.assert_called_once()
        self.assertEqual(picker.call_args.args[2], str(self.root))
        self.assertEqual(captured["kind"], "organize")
        plan = captured["plan"]
        self.assertEqual(plan.destination_root, str(destination.resolve()))
        self.assertEqual(
            Path(plan.moves[0].primary_destination).parent,
            destination.resolve() / "张三",
        )

    def test_organize_people_cancel_folder_picker_does_nothing(self):
        w = self.window
        key = main.normalized_path(self.image_path)
        w.face_names_by_path = {key: ["张三"]}
        with patch.object(main.QFileDialog, "getExistingDirectory", return_value="") as picker, \
                patch.object(w.people, "start") as start, \
                patch.object(w.people, "worker", None):
            w.organize_people_folders()
        picker.assert_called_once()
        start.assert_not_called()

    def test_workbench_number_keys_rate_in_both_shortcut_presets(self):
        w = self.window
        w.mode.setCurrentIndex(0)
        card = w.cards[0]
        w.prefs.setValue('shortcuts', 'lightroom')
        w._shortcuts()
        w.activateWindow()
        w.setFocus()
        QTest.keyClick(w, Qt.Key.Key_4)
        self.app.processEvents()
        self.assertEqual(w.catalog.get_state(card).rating, 4)
        QTest.keyClick(w, Qt.Key.Key_2, Qt.KeyboardModifier.KeypadModifier)
        self.app.processEvents()
        self.assertEqual(w.catalog.get_state(card).rating, 2)
        w.person.setFocus()
        QTest.keyClick(w.person, Qt.Key.Key_5)
        self.app.processEvents()
        self.assertEqual(w.catalog.get_state(card).rating, 2)
        w.person.clear()
        w.setFocus()
        QTest.keyClick(w, Qt.Key.Key_0)
        self.app.processEvents()
        self.assertEqual(w.catalog.get_state(card).rating, 0)

    def test_help_dots_open_tutorials_and_filter_sits_beside_flags(self):
        w = self.window
        strip = w.media_overlay.layout()
        self.assertEqual(strip.indexOf(w.filter_button), strip.indexOf(w.reject_button) + 1)
        topics = {
            'folder_help_button': 'navigation',
            'person_help_button': 'people',
            'workbench_help_button': 'workbench',
            'filter_help_button': 'filter',
        }
        for attr, topic in topics.items():
            button = getattr(w, attr)
            self.assertEqual(button.objectName(), 'helpDot')
            self.assertEqual(button.property('helpTopic'), topic)
            with patch.object(main, 'TutorialDialog') as dialog_cls:
                dialog_cls.return_value.exec.return_value = 0
                button.click()
                dialog_cls.assert_called_once_with(w, topic)
                dialog_cls.return_value.exec.assert_called_once()
        self.assertEqual(w.people.title_help_button.property('helpTopic'), 'people')
        workbench_dialog = main.TutorialDialog(w, 'workbench')
        self.assertIn('1–5', workbench_dialog.body_label.text())
        self.assertIn('筛选按钮已移到旗标旁边', workbench_dialog.body_label.text())
        people_dialog = main.TutorialDialog(w, 'people')
        self.assertIn('人物组卡片', people_dialog.body_label.text())
        self.assertIn('LocalFrameData', people_dialog.body_label.text())

    def test_settings_categories_feedback_and_smooth_slider_updates(self):
        w = self.window
        d = main.SettingsDialog(w)
        d.show(); self.app.processEvents()
        self.assertEqual(len(d.category_buttons), 4)
        self.assertEqual(d.stack.currentIndex(), 0)
        d.category_buttons[2].click(); self.app.processEvents()
        self.assertEqual(d.stack.currentIndex(), 2)
        self.assertTrue(d.category_buttons[2].isChecked())
        d.category_buttons[3].click(); self.app.processEvents()
        self.assertEqual(d.stack.currentIndex(), 3)
        self.assertEqual(d.feedback_qq_label.text(), "QQ：2056827535")
        d.copy_qq_button.click(); self.app.processEvents()
        self.assertEqual(QApplication.clipboard().text(), "2056827535")
        rows = d.findChildren(main.QFrame, "settingsRow")
        self.assertGreaterEqual(len(rows), 12)
        # Dragging must not rebuild the app stylesheet on every slider tick.
        with patch.object(w, "apply_preferences") as apply_mock:
            d.glass.setSliderDown(True)
            d.glass.setValue(81)
            self.assertEqual(apply_mock.call_count, 0)
            d.glass.setSliderDown(False)
            if apply_mock.call_count == 0:
                d._flush_slider()
            self.assertEqual(apply_mock.call_count, 1)
        self.assertEqual(d.glass_value.text(), "81%")
        d.close()

    def test_light_theme_popover_and_preview_overlay_contrast(self):
        w = self.window
        w.prefs.setValue('theme', 'light'); w.apply_preferences(); self.app.processEvents()
        style = main.build_style(False, '#586fe8', 55)
        self.assertIn('QFrame#filterPopover QLabel { color: #eef1f8;', style)
        self.assertIn('QFrame#previewOverlay QPushButton#overlayIconButton[active="true"]', style)
        self.assertIn('QFrame#previewOverlay QPushButton#star:checked', style)
        self.assertEqual(w.preview.styleSheet().split('background: ', 1)[1].split(';', 1)[0], main.window_color(False))
        # Preview action icons are drawn with light ink even in light mode.
        pixmap = w.filter_button.icon().pixmap(16, 16)
        image = pixmap.toImage()
        light_pixels = sum(
            1 for y in range(image.height()) for x in range(image.width())
            if image.pixelColor(x, y).alpha() > 60 and image.pixelColor(x, y).lightness() > 180
        )
        self.assertGreater(light_pixels, 0)
        # The dark popover uses explicit light ink for its labels and option buttons.
        w.filter_button.click(); self.pump_until(lambda: w.filter_popover.isVisible(), 2)
        w._show_filter_star_menu(3); self.app.processEvents()
        popup_image = w.filter_popover.grab().toImage()
        self.assertGreater(popup_image.width(), 100)
        w.filter_popover.hide(); w._hide_filter_star_menu(adjust=False)

    def test_list_view_removed_from_navigation_and_layouts(self):
        w = self.window
        self.assertEqual([b.text() for b in w.nav_buttons], ['图库', '卡片网格', '人物'])
        self.assertEqual([w.mode.itemText(i) for i in range(w.mode.count())], ['大图工作台', '卡片网格', '人物'])
        self.assertFalse(hasattr(main.ThumbnailDelegate, 'paint_list_row'))
        self.assertFalse(hasattr(main.ThumbnailDelegate, 'ROW_HEIGHT'))
        w.mode.setCurrentIndex(1)
        self.pump_until(lambda: w.cards_view.viewMode() == w.cards_view.ViewMode.IconMode
                        and w.cards_view.isWrapping() and w.cards_view.gridSize().width() == 224, 3)
        self.assertFalse(w.cards_view.property('listMode'))
        self.assertEqual(w.cards_view.itemDelegate().__class__, main.ThumbnailDelegate)
        # People workspace stays reachable as the last navigation item.
        w.mode.setCurrentIndex(2)
        self.app.processEvents()
        self.assertEqual(w.workspace_stack.currentIndex(), 1)
        self.assertEqual(w.mode.currentIndex(), 2)
        w.mode.setCurrentIndex(0)
        self.app.processEvents()
        self.assertEqual(w.workspace_stack.currentIndex(), 0)
        self.assertEqual(w.cards_view.viewMode(), w.cards_view.ViewMode.IconMode)
        self.assertFalse(w.cards_view.isWrapping())

    def test_onboarding_covers_format_face_button_and_manual_face_box(self):
        w = self.window
        overlay = w.show_onboarding(force=True)
        self.app.processEvents()
        try:
            self.assertEqual(len(overlay.steps), 8)
            self.assertEqual(overlay.dots.count, 8)
            self.assertEqual(overlay.illustration.step, 0)
            overlay.set_step(3); self.app.processEvents()
            self.assertIn('格式', overlay.title_label.text())
            self.assertIn('单击', overlay.body_label.text())
            self.assertIn('双击', overlay.body_label.text())
            point = w.files.mapTo(w.central, QPoint(0, 0))
            self.assertTrue(overlay.target_rect.intersects(QRect(point, w.files.size())))
            overlay.set_step(4); self.app.processEvents()
            self.assertIn('人脸', overlay.title_label.text())
            self.assertIn('右上角', overlay.title_label.text())
            point = w.face_button.mapTo(w.central, QPoint(0, 0))
            self.assertTrue(overlay.target_rect.intersects(QRect(point, w.face_button.size())))
            overlay.set_step(5); self.app.processEvents()
            self.assertIn('框选', overlay.title_label.text())
            self.assertIn('拖拽', overlay.body_label.text())
            point = w.preview.mapTo(w.central, QPoint(0, 0))
            preview_rect = QRect(point, w.preview.size())
            self.assertTrue(preview_rect.contains(overlay.target_rect.center()))
            for step in (3, 4, 5):
                overlay.set_step(step)
                overlay.illustration.phase = 0.37
                overlay.illustration.update()
                self.app.processEvents()
                self.assertIsInstance(overlay.illustration, main.GuideIllustration)
                self.assertFalse(overlay.illustration.grab().toImage().isNull())
            en = main.OnboardingOverlay.STEPS_EN
            self.assertEqual(len(en), 8)
            self.assertTrue(any('Format' in title for title, _ in en))
            self.assertTrue(any('Face button' in title for title, _ in en))
            self.assertTrue(any('Draw a face box' in title for title, _ in en))
        finally:
            if w._onboarding_overlay is overlay:
                overlay.finish(True)

    def test_onboarding_spotlight_animation_and_replay(self):
        w = self.window
        w.prefs.setValue('onboardingSeen', False); w.prefs.sync()
        overlay = w.show_onboarding(force=True)
        self.assertIsNotNone(overlay)
        self.app.processEvents()
        self.assertEqual(overlay.step_index, 0)
        self.assertTrue(overlay.target_rect.isValid())
        self.assertEqual(overlay.card.objectName(), 'guideCard')
        self.assertEqual(overlay.close_button.objectName(), 'guideClose')
        self.assertTrue(overlay.close_button.isVisible())
        self.assertIn('QLabel#guideTitle { color: #111827', overlay.styleSheet())
        self.assertIn('#dc2626', overlay.styleSheet())
        self.assertTrue(overlay._timer.isActive())
        before = overlay.illustration.phase
        overlay._tick()
        self.assertGreater(overlay.illustration.phase, before)
        # White card, black text, prominent red close cross.
        card_image = overlay.card.grab().toImage()
        background = card_image.pixelColor(card_image.width() // 2, 12)
        self.assertGreater(min(background.red(), background.green(), background.blue()), 235)
        close_image = overlay.close_button.grab().toImage()
        red_pixels = sum(
            1 for y in range(close_image.height()) for x in range(close_image.width())
            if (lambda c: c.red() > 170 and c.green() < 110 and c.blue() < 110)(close_image.pixelColor(x, y))
        )
        self.assertGreater(red_pixels, 10)
        for step in range(1, len(overlay.steps)):
            overlay.next_step(); self.app.processEvents()
            self.assertEqual(overlay.step_index, step)
            self.assertTrue(overlay.target_rect.isValid())
            self.assertEqual(overlay.illustration.step, step)
        overlay.next_step(); self.app.processEvents()
        self.assertIsNone(w._onboarding_overlay)
        self.assertTrue(w.prefs.value('onboardingSeen', False, type=bool))
        replay = w.replay_onboarding(); self.app.processEvents()
        self.assertIsNotNone(replay)
        replay.skip_button.click(); self.app.processEvents()
        self.assertIsNone(w._onboarding_overlay)
        self.assertTrue(w.prefs.value('onboardingSeen', False, type=bool))
        # Settings exposes a replay entry for the tour.
        dialog = main.SettingsDialog(w)
        dialog.show(); self.app.processEvents()
        self.assertEqual(dialog.guide_button.objectName(), 'quiet')
        dialog.guide_button.click()
        self.pump_until(lambda: w._onboarding_overlay is not None, 2)
        self.assertIsNotNone(w._onboarding_overlay)
        w._onboarding_overlay.close_button.click(); self.app.processEvents()
        self.assertIsNone(w._onboarding_overlay)

if __name__ == '__main__':
    unittest.main(verbosity=2)
