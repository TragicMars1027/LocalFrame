from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from archive_core import normalized_path
from folder_selector_models import FolderActionId
from folder_selector_widgets import FolderTreeSelector


class FolderTreeSelectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "photos"
        self.left = self.root / "west" / "day" / "selects"
        self.right = self.root / "east" / "day" / "selects"
        self.nested = self.left / "detail"
        for path in (self.nested, self.right):
            path.mkdir(parents=True)
        self.tree = FolderTreeSelector(settings=None)
        self.tree.set_root(str(self.root))
        self.tree.addItem("全部文件夹", "")
        self.tree.addItem(self.root.name, normalized_path(self.root))
        self.tree.addItem("selects", normalized_path(self.left))
        self.tree.addItem("detail", normalized_path(self.nested))
        self.tree.addItem("selects", normalized_path(self.right))
        self.tree.population_complete()

    def tearDown(self):
        self.tree.close()
        self.temp.cleanup()

    def test_flat_compatibility_count_find_and_tooltip(self):
        self.assertEqual(self.tree.count(), 5)
        self.assertEqual(self.tree.findData(normalized_path(self.left)), 2)
        self.tree.setCurrentIndex(2)
        self.assertEqual(self.tree.currentData(), normalized_path(self.left))
        self.assertEqual(self.tree.currentText(), "selects")
        self.assertIn("west", self.tree.currentItem().toolTip())

    def test_real_path_hierarchy_inserts_missing_ancestors(self):
        root_path = normalized_path(self.root)
        west_path = normalized_path(self.root / "west")
        day_path = normalized_path(self.left.parent)
        root_item = self.tree.item(1)
        self.assertEqual(root_item.data(0, Qt.ItemDataRole.UserRole), root_path)
        west = self.tree._items[west_path]
        day = self.tree._items[day_path]
        selects = self.tree._items[normalized_path(self.left)]
        detail = self.tree._items[normalized_path(self.nested)]
        self.assertIs(west.parent(), root_item)
        self.assertIs(day.parent(), west)
        self.assertIs(selects.parent(), day)
        self.assertIs(detail.parent(), selects)

    def test_ancestor_folder_is_selectable_by_path_and_exposes_current_data(self):
        day_path = normalized_path(self.left.parent)
        day = self.tree._items[day_path]
        self.assertTrue(day.flags() & Qt.ItemFlag.ItemIsSelectable)
        received = []
        self.tree.currentIndexChanged.connect(received.append)
        self.assertTrue(self.tree.select_path(day_path))
        self.app.processEvents()
        self.assertEqual(self.tree.currentData(), day_path)
        self.assertEqual(received[-1], 0)
        self.assertFalse(self.tree.select_path(normalized_path(self.root / "missing")))

    def test_counts_show_after_names_and_survive_relabel(self):
        counts = {
            normalized_path(self.root): 7,
            normalized_path(self.root / "west"): 5,
            normalized_path(self.left.parent): 5,
            normalized_path(self.left): 3,
            normalized_path(self.nested): 1,
            normalized_path(self.root / "east"): 2,
            normalized_path(self.right.parent): 2,
            normalized_path(self.right): 2,
        }
        self.tree.set_counts(counts)
        self.assertEqual(self.tree._items[normalized_path(self.left)].text(0), "selects (3)")
        self.assertEqual(self.tree._items[normalized_path(self.left.parent)].text(0), "day (5)")
        self.assertEqual(self.tree._items[normalized_path(self.root)].text(0), "photos (7)")
        self.assertEqual(self.tree._items[normalized_path(self.nested)].text(0), "detail (1)")
        self.tree.setCurrentIndex(self.tree.findData(normalized_path(self.left)))
        self.assertEqual(self.tree.currentText(), "selects (3)")
        # Re-adding a scanned scope keeps its count; changing the all-folders
        # language text also preserves the total.
        self.tree.addItem("selects", normalized_path(self.left))
        self.assertEqual(self.tree._items[normalized_path(self.left)].text(0), "selects (3)")
        self.tree.addItem("全部文件夹", "", count=7)
        self.assertEqual(self.tree.item(0).text(0), "全部文件夹 (7)")
        self.tree.addItem("All folders", "")
        self.assertEqual(self.tree.item(0).text(0), "All folders (7)")

    def test_sibling_branches_use_accordion_expansion(self):
        west = self.tree._items[normalized_path(self.root / "west")]
        east = self.tree._items[normalized_path(self.root / "east")]
        self.tree.expandItem(west)
        self.tree.expandItem(east)

        # Scan/selection restoration is programmatic and must not collapse
        # siblings.  The accordion slot applies to direct user expansion.
        self.assertTrue(west.isExpanded())
        self.assertTrue(east.isExpanded())
        self.tree._collapse_sibling_branches(east)

        self.assertFalse(west.isExpanded())
        self.assertTrue(east.isExpanded())

    def test_selection_emits_flat_index(self):
        received = []
        self.tree.currentIndexChanged.connect(received.append)
        self.tree.setCurrentIndex(3)
        self.app.processEvents()
        self.assertEqual(received[-1], 3)
        self.assertEqual(self.tree.currentData(), normalized_path(self.nested))

    def test_pin_and_remove_record_are_local_only(self):
        path = normalized_path(self.left)
        self.tree._perform_action(FolderActionId.PIN.value, path)
        self.assertIn(path, self.tree.store.pinned_ids)
        item = self.tree.item(self.tree.findData(path))
        self.assertTrue(item.font(0).bold())

        self.tree.setCurrentIndex(self.tree.findData(path))
        self.tree._perform_action(FolderActionId.REMOVE_RECORD.value, path)
        self.assertTrue(item.isHidden())
        self.assertEqual(self.tree.currentData(), "")
        # Flat scanned count remains stable for batched MainWindow population.
        self.assertEqual(self.tree.count(), 5)

    def test_create_folder_validation_and_disk_side_effect(self):
        parent = normalized_path(self.root)
        self.assertEqual(self.tree._validate_and_create(parent, "  "), "文件夹名称不能为空")
        self.assertEqual(self.tree._validate_and_create(parent, "west"), "同级目录已存在同名文件夹")
        error = self.tree._validate_and_create(parent, "fresh_folder")
        self.assertEqual(error, "")
        self.assertTrue((self.root / "fresh_folder").is_dir())

    def test_recent_root_is_retained_and_can_be_deleted_without_disk_change(self):
        old_root = normalized_path(self.root)
        other_root = self.root.parent / "photos_two"
        other_root.mkdir(exist_ok=True)
        try:
            self.tree.set_root(str(other_root))
            self.tree.clear()
            self.tree.addItem("全部文件夹", "")
            self.tree.addItem(other_root.name, normalized_path(other_root))
            self.tree.population_complete()

            self.assertIn(old_root, self.tree.store.recent_roots)
            self.assertIn(old_root, self.tree._recent_paths)
            self.assertTrue(self.root.exists())

            received = []
            self.tree.scanRequested.connect(received.append)
            recent_item = None
            for i in range(self.tree.topLevelItemCount()):
                candidate = self.tree.topLevelItem(i)
                if candidate.data(0, Qt.ItemDataRole.UserRole) == old_root:
                    recent_item = candidate
                    break
            self.assertIsNotNone(recent_item)
            self.tree._on_item_double_clicked(recent_item, 0)
            self.assertEqual(received, [old_root])

            self.tree._perform_action(FolderActionId.REMOVE_RECORD.value, old_root)
            self.assertNotIn(old_root, self.tree._recent_paths)
            self.assertIn(old_root, self.tree.store.deleted_roots)
            self.assertTrue(self.root.exists())
        finally:
            other_root.rmdir()

    def test_default_menu_never_exposes_real_delete(self):
        actions = self.tree.actions_for_path(normalized_path(self.left))
        delete = next(a for a in actions if a.id == FolderActionId.DELETE.value)
        self.assertFalse(delete.visible)
        self.assertTrue(any(a.id == FolderActionId.COPY_PATH.value for a in actions))
        self.assertTrue(any(a.id == FolderActionId.REVEAL.value for a in actions))


if __name__ == "__main__":
    unittest.main()
