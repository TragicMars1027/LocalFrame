from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import app_storage as store
from archive_core import Catalog, normalized_path, scan_media


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.photos = self.base / "photos"
        self.photos.mkdir()
        env = patch.dict(os.environ, LOCALFRAME_DATA_DIR=str(self.base / "data"),
                         LOCALAPPDATA=str(self.base / "legacy"))
        env.start()
        self.addCleanup(env.stop)

    def test_default_data_dir_is_beside_application(self):
        expected = Path(store.__file__).resolve().parent / "LocalFrameData"
        self.assertEqual(store.default_data_dir(), expected)
        self.assertEqual(Path(store.DEFAULT_DATA_DIR), expected)

    def test_bad_default_never_uses_local_appdata(self):
        blocked = self.base / "not-dir"
        blocked.touch()
        with patch.dict(os.environ, LOCALFRAME_DATA_DIR=""), patch.object(store, "DEFAULT_DATA_DIR", blocked):
            with self.assertRaises(OSError):
                store.data_root()
        self.assertFalse((self.base / "legacy").exists())

    def test_legacy_data_is_copied_once_into_local_frame_data(self):
        app_dir = self.base / "app"
        app_dir.mkdir()
        new_root = app_dir / "LocalFrameData"
        legacy = self.base / "legacy-data"
        (legacy / "faces" / "abc").mkdir(parents=True)
        (legacy / "catalogs" / "def").mkdir(parents=True)
        (legacy / "faces" / "abc" / "faces.sqlite3").write_bytes(b"faces")
        (legacy / "catalogs" / "def" / "catalog.sqlite3").write_bytes(b"catalog")
        (legacy / "preferences.ini").write_text("[General]\ntheme=dark\n", encoding="utf-8")
        with patch.dict(os.environ, LOCALFRAME_DATA_DIR=""), \
                patch.object(store, "default_data_dir", return_value=new_root), \
                patch.object(store, "DEFAULT_DATA_DIR", new_root), \
                patch.object(store, "LEGACY_DATA_DIR", legacy):
            self.assertEqual(store.data_root(), new_root)
        self.assertEqual((new_root / "faces" / "abc" / "faces.sqlite3").read_bytes(), b"faces")
        self.assertEqual((new_root / "catalogs" / "def" / "catalog.sqlite3").read_bytes(), b"catalog")
        self.assertIn("theme=dark", (new_root / "preferences.ini").read_text(encoding="utf-8"))
        self.assertTrue((legacy / "faces" / "abc" / "faces.sqlite3").is_file())

    def test_old_settings_cleanup_requires_exact_plain_file(self):
        old = self.base / "settings.txt"
        old.write_text("D:/photos\n", encoding="utf-8")
        self.assertFalse(store.remove_legacy_root_file(old, "D:/other"))
        self.assertTrue(old.is_file())
        self.assertTrue(store.remove_legacy_root_file(old, "D:/photos"))
        self.assertFalse(old.exists())

    def test_wal_snapshot_and_concurrent_publish(self):
        src, dst = self.base / "legacy.db", self.base / "new.db"
        with closing(sqlite3.connect(src)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("CREATE TABLE note(value TEXT)")
            writer.execute("INSERT INTO note VALUES ('wal')")
            writer.commit()
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(lambda _: store.migrate_sqlite(src, dst), range(8)))
            self.assertEqual(results.count(True), 1)
            self.assertTrue(Path(str(src) + "-wal").is_file())
            writer.execute("INSERT INTO note VALUES ('later')")
            writer.commit()
            self.assertEqual(writer.execute("SELECT count(*) FROM note").fetchone()[0], 2)
        with closing(sqlite3.connect(dst)) as db:
            self.assertEqual(db.execute("SELECT value FROM note").fetchall(), [("wal",)])
            db.execute("INSERT INTO note VALUES ('new edit')")
            db.commit()
            self.assertFalse(store.migrate_sqlite(src, dst))
            self.assertEqual(db.execute("SELECT count(*) FROM note").fetchone()[0], 2)

    def test_wrong_schema_never_masks_old_catalog(self):
        src = self.photos / ".localframe" / "catalog.sqlite3"
        src.parent.mkdir()
        with closing(sqlite3.connect(src)) as db:
            db.execute("CREATE TABLE unrelated(note TEXT)")
        with self.assertRaises(sqlite3.DatabaseError):
            Catalog(self.photos)
        self.assertTrue(src.exists())
        self.assertFalse((store.root_data_dir("catalogs", self.photos) / src.name).exists())

    def test_rejects_directory_junction_before_access(self):
        target = self.base / "user-data"
        target.mkdir()
        original = target / "catalog.sqlite3"
        original.write_bytes(b"not ours")
        link = self.photos / ".localframe"
        if os.name == "nt":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        else:
            link.symlink_to(target, target_is_directory=True)
        with self.assertRaises(OSError):
            Catalog(self.photos)
        self.assertEqual(original.read_bytes(), b"not ours")

    def test_release_user_fallback_and_readonly_sidecar(self):
        key = hashlib.sha256(normalized_path(self.photos).encode("utf-8", "surrogatepass")).hexdigest()[:24]
        legacy = self.base / "legacy" / "LocalFrame" / "catalogs" / key / "catalog.sqlite3"
        legacy.parent.mkdir(parents=True)
        with closing(sqlite3.connect(legacy)) as db:
            db.execute("CREATE TABLE files(path_key TEXT PRIMARY KEY, path TEXT, card_key TEXT, size INTEGER, mtime_ns INTEGER, seen_at TEXT)")
            db.execute("INSERT INTO files VALUES ('old','p','c',1,1,'t')")
            db.commit()
        (self.photos / "a.jpg").write_bytes(b"jpg")
        card = scan_media(self.photos).cards[0]
        with Catalog(self.photos) as cat, patch("archive_core.write_windows_rating", side_effect=PermissionError("read-only")), patch("archive_core.write_xmp", side_effect=PermissionError("read-only")):
            self.assertEqual(cat.db.execute("SELECT path_key FROM files").fetchone()[0], "old")
            self.assertTrue(cat.apply_to_card(card, "rating", 5))
            self.assertTrue(cat.apply_to_card(card, "flag", "keep"))
        with Catalog(self.photos) as cat:
            self.assertEqual(cat.get_state(card).rating, 5)
        self.assertFalse((self.photos / ".localframe").exists())
        self.assertTrue(legacy.is_file())
