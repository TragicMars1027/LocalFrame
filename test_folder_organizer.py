from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from archive_core import Catalog, normalized_path, scan_media_fast
from face_groups import FaceLibrary
from folder_organizer import (
    apply_plan,
    build_plan,
    media_card_key,
    safe_person_folder_name,
    unique_folder_name,
)


class FolderOrganizerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "photos"
        self.root.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def _write(self, relative: str, content: bytes = b"sample") -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_safe_folder_name_handles_windows_invalid_characters(self):
        self.assertEqual(safe_person_folder_name('张 三/?:*'), "张 三____")
        self.assertEqual(safe_person_folder_name("CON"), "_CON")
        self.assertEqual(safe_person_folder_name("  ."), "未命名人物")

    def test_existing_person_folder_can_get_unique_copy_name(self):
        (self.root / "张三").mkdir()
        self.assertEqual(unique_folder_name(self.root, "张三"), "张三 (2)")

    def test_marked_conflict_replace_backs_up_old_file(self):
        source = self._write("in/a.jpg", b"new-photo")
        old_destination = self._write("张三/a.jpg", b"old-photo")
        card = scan_media_fast(self.root).cards[0]
        names = {normalized_path(source): ["张三"]}

        plan = build_plan(self.root, [card], names, conflict_policy="mark")
        self.assertEqual(len(plan.moves), 1)
        self.assertTrue(plan.moves[0].conflict)
        for item in plan.moves[0].files:
            item.replace = True

        backup_dir = self.root / ".conflict-backup"
        report = apply_plan(plan, backup_dir=backup_dir)

        self.assertFalse(report["failures"])
        self.assertEqual(old_destination.read_bytes(), b"new-photo")
        backups = [path for path in backup_dir.iterdir() if path.is_file()]
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b"old-photo")
        self.assertEqual(len(report["replaced_files"]), 1)

    def test_move_card_moves_formats_sidecars_and_remaps_indexes(self):
        jpg = self._write("a.jpg", b"jpg-bytes")
        raw = self._write("a.cr3", b"raw-bytes")

        scanned = scan_media_fast(self.root)
        self.assertEqual(len(scanned.cards), 1)
        card = scanned.cards[0]

        catalog = Catalog(self.root)
        catalog.reconcile(card)
        catalog.apply_to_card(card, "rating", 5)
        catalog.apply_to_card(card, "flag", "keep")
        catalog_db = catalog.path
        catalog.close()
        self.assertTrue(Path(str(jpg) + ".xmp").is_file())
        self.assertTrue(Path(str(raw) + ".xmp").is_file())

        face_db = FaceLibrary.database_path(self.root)
        with FaceLibrary(self.root) as library:
            person_id = library.db.execute(
                "INSERT INTO people(name, locked) VALUES(?, 1)", ("张三",)
            ).lastrowid
            face_key = FaceLibrary.relative_key(self.root, jpg)
            library.db.execute(
                "INSERT INTO photos(path, size, mtime) VALUES(?, ?, ?)",
                (face_key, jpg.stat().st_size, 1),
            )
            library.db.execute(
                """INSERT INTO faces(person, path, x, y, w, h, feature)
                   VALUES(?, ?, 1, 2, 3, 4, ?)""",
                (person_id, face_key, b"feature"),
            )
            library.db.commit()

        names_by_path = {normalized_path(jpg): ["张三"]}
        plan = build_plan(self.root, scanned.cards, names_by_path)
        self.assertEqual(plan.card_count, 1)
        self.assertEqual(plan.file_count, 4)
        self.assertEqual(plan.moves[0].folder, "张三")

        report = apply_plan(
            plan,
            face_db_path=face_db,
            catalog_db_path=catalog_db,
        )

        self.assertEqual(len(report["moved_cards"]), 1)
        self.assertEqual(report["moved_files"], 4)
        self.assertFalse(jpg.exists())
        self.assertFalse(raw.exists())
        destination_jpg = self.root / "张三" / "a.jpg"
        destination_raw = self.root / "张三" / "a.cr3"
        self.assertTrue(destination_jpg.is_file())
        self.assertTrue(destination_raw.is_file())
        self.assertTrue(Path(str(destination_jpg) + ".xmp").is_file())
        self.assertTrue(Path(str(destination_raw) + ".xmp").is_file())

        new_key = FaceLibrary.relative_key(self.root, destination_jpg)
        with sqlite3.connect(face_db) as db:
            face_path = db.execute("SELECT path FROM faces").fetchone()[0]
            photo_path = db.execute("SELECT path FROM photos").fetchone()[0]
        self.assertEqual(face_path, new_key)
        self.assertEqual(photo_path, new_key)

        new_card_key = media_card_key(destination_jpg.parent, "a")
        with sqlite3.connect(catalog_db) as db:
            file_row = db.execute(
                "SELECT path_key, card_key FROM files WHERE path LIKE ?",
                ("%a.jpg",),
            ).fetchone()
            mark_row = db.execute(
                "SELECT card_key, rating FROM card_marks WHERE card_key=?",
                (new_card_key,),
            ).fetchone()
            old_file_count = db.execute(
                "SELECT COUNT(*) FROM files WHERE path_key=?",
                (normalized_path(jpg),),
            ).fetchone()[0]
        self.assertEqual(file_row[0], normalized_path(destination_jpg))
        self.assertEqual(file_row[1], new_card_key)
        self.assertEqual(mark_row, (new_card_key, 5))
        self.assertEqual(old_file_count, 0)

    def test_multi_person_card_is_skipped(self):
        self._write("group.jpg")
        scanned = scan_media_fast(self.root)
        jpg = self.root / "group.jpg"
        plan = build_plan(
            self.root,
            scanned.cards,
            {normalized_path(jpg): ["张三", "李四"]},
        )
        self.assertEqual(plan.moves, [])
        self.assertEqual(len(plan.skipped), 1)
        self.assertIn("多个命名人物", plan.skipped[0].reason)
        self.assertTrue(jpg.exists())

    def test_existing_destination_uses_common_stem_numbering(self):
        jpg = self._write("a.jpg", b"new")
        self._write("张三/a.jpg", b"old")
        scanned = scan_media_fast(self.root)
        plan = build_plan(
            self.root,
            scanned.cards,
            {normalized_path(jpg): ["张三"]},
        )
        self.assertEqual(plan.card_count, 1)
        destination = Path(plan.moves[0].primary_destination)
        self.assertEqual(destination.parent.name, "张三")
        self.assertTrue(destination.name.startswith("a (2)"))
        apply_plan(plan)
        self.assertTrue((self.root / "张三" / "a.jpg").read_bytes() == b"old")
        self.assertTrue(destination.is_file())

    def test_custom_destination_inside_root_remaps_indexes(self):
        jpg = self._write("a.jpg", b"jpg-bytes")
        scanned = scan_media_fast(self.root)
        card = scanned.cards[0]
        catalog = Catalog(self.root)
        catalog.reconcile(card)
        catalog.apply_to_card(card, "rating", 4)
        catalog_db = catalog.path
        catalog.close()
        face_db = FaceLibrary.database_path(self.root)
        with FaceLibrary(self.root) as library:
            person_id = library.db.execute(
                "INSERT INTO people(name, locked) VALUES(?, 1)", ("张三",)
            ).lastrowid
            face_key = FaceLibrary.relative_key(self.root, jpg)
            library.db.execute(
                "INSERT INTO photos(path, size, mtime) VALUES(?, ?, ?)",
                (face_key, jpg.stat().st_size, 1),
            )
            library.db.execute(
                "INSERT INTO faces(person, path, x, y, w, h, feature) VALUES(?, ?, 1, 2, 3, 4, ?)",
                (person_id, face_key, b"feature"),
            )
            library.db.commit()

        destination_root = self.root / "导出"
        destination_root.mkdir()
        plan = build_plan(
            self.root,
            scanned.cards,
            {normalized_path(jpg): ["张三"]},
            destination_root=destination_root,
        )
        self.assertEqual(plan.destination_root, str(destination_root.resolve()))
        destination_jpg = destination_root / "张三" / "a.jpg"
        self.assertEqual(Path(plan.moves[0].primary_destination), destination_jpg)
        report = apply_plan(plan, face_db_path=face_db, catalog_db_path=catalog_db)
        self.assertFalse(report["failures"])
        self.assertTrue(destination_jpg.is_file())
        new_key = FaceLibrary.relative_key(self.root, destination_jpg)
        with sqlite3.connect(face_db) as db:
            self.assertEqual(db.execute("SELECT path FROM photos").fetchone()[0], new_key)
            self.assertEqual(db.execute("SELECT path FROM faces").fetchone()[0], new_key)
        new_card_key = media_card_key(destination_jpg.parent, "a")
        with sqlite3.connect(catalog_db) as db:
            self.assertEqual(
                db.execute("SELECT card_key FROM files WHERE path_key=?", (normalized_path(destination_jpg),)).fetchone()[0],
                new_card_key,
            )
            self.assertEqual(
                db.execute("SELECT rating FROM card_marks WHERE card_key=?", (new_card_key,)).fetchone()[0],
                4,
            )

    def test_custom_destination_outside_root_moves_files_and_clears_root_indexes(self):
        jpg = self._write("a.jpg", b"jpg-bytes")
        xmp = Path(str(jpg) + ".xmp")
        xmp.write_text("<xmp/>", encoding="utf-8")
        scanned = scan_media_fast(self.root)
        card = scanned.cards[0]
        catalog = Catalog(self.root)
        catalog.reconcile(card)
        catalog.apply_to_card(card, "rating", 5)
        catalog_db = catalog.path
        catalog.close()
        face_db = FaceLibrary.database_path(self.root)
        with FaceLibrary(self.root) as library:
            person_id = library.db.execute(
                "INSERT INTO people(name, locked) VALUES(?, 1)", ("张三",)
            ).lastrowid
            face_key = FaceLibrary.relative_key(self.root, jpg)
            library.db.execute(
                "INSERT INTO photos(path, size, mtime) VALUES(?, ?, ?)",
                (face_key, jpg.stat().st_size, 1),
            )
            library.db.execute(
                "INSERT INTO photo_overrides(path, skip_detect) VALUES(?, 1)",
                (face_key,),
            )
            library.db.execute(
                "INSERT INTO faces(person, path, x, y, w, h, feature) VALUES(?, ?, 1, 2, 3, 4, ?)",
                (person_id, face_key, b"feature"),
            )
            library.db.commit()

        destination_root = Path(self.temp.name) / "outside"
        destination_root.mkdir()
        plan = build_plan(
            self.root,
            scanned.cards,
            {normalized_path(jpg): ["张三"]},
            destination_root=destination_root,
        )
        destination_jpg = destination_root / "张三" / "a.jpg"
        self.assertEqual(Path(plan.moves[0].primary_destination), destination_jpg)
        report = apply_plan(plan, face_db_path=face_db, catalog_db_path=catalog_db)
        self.assertFalse(report["failures"])
        self.assertFalse(jpg.exists())
        self.assertFalse(xmp.exists())
        self.assertEqual(destination_jpg.read_bytes(), b"jpg-bytes")
        self.assertTrue(Path(str(destination_jpg) + ".xmp").is_file())
        with sqlite3.connect(face_db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM photos").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM photo_overrides").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM faces").fetchone()[0], 0)
        with sqlite3.connect(catalog_db) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM files").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM card_marks").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
