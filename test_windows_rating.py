from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from archive_core import Catalog, normalized_path, read_xmp, scan_media_fast, sidecar_path
from windows_rating import (
    WindowsRatingUnsupported,
    property_value_to_stars,
    read_windows_rating,
    stars_to_property_value,
    supports_windows_rating,
    write_windows_rating,
)


class RatingMappingTests(unittest.TestCase):
    def test_canonical_property_values_and_explorer_buckets(self):
        self.assertEqual([stars_to_property_value(n) for n in range(6)], [0, 1, 25, 50, 75, 99])
        self.assertEqual(property_value_to_stars(0), 0)
        for value, expected in ((1, 1), (12, 1), (13, 2), (37, 2), (38, 3), (62, 3), (63, 4), (87, 4), (88, 5), (99, 5)):
            self.assertEqual(property_value_to_stars(value), expected)
        with self.assertRaises(ValueError):
            stars_to_property_value(6)

    def test_only_windows_writable_photo_formats_are_selected(self):
        self.assertTrue(supports_windows_rating("a.JPG"))
        self.assertTrue(supports_windows_rating("a.jpeg"))
        self.assertTrue(supports_windows_rating("a.tiff"))
        for name in ("a.png", "a.psd", "a.cr3", "a.webp", "a.gif"):
            self.assertFalse(supports_windows_rating(name))


@unittest.skipUnless(os.name == "nt", "Windows property store required")
class WindowsRatingIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def _photo(self, name: str, size=(96, 64)) -> Path:
        path = self.root / name
        Image.new("RGB", size, (118, 82, 54)).save(path)
        return path

    def test_write_read_clear_jpg_and_tiff(self):
        for name in ("photo.JPG", "photo.TIF"):
            path = self._photo(name)
            self.assertEqual(read_windows_rating(path), 0)
            self.assertTrue(write_windows_rating(path, 3))
            self.assertEqual(read_windows_rating(path), 3)
            self.assertFalse(write_windows_rating(path, 3))
            self.assertTrue(write_windows_rating(path, 5))
            self.assertEqual(read_windows_rating(path), 5)
            self.assertTrue(write_windows_rating(path, 0))
            self.assertEqual(read_windows_rating(path), 0)

    def test_png_is_rejected_as_native_rating_target(self):
        path = self._photo("photo.png")
        with self.assertRaises(WindowsRatingUnsupported):
            read_windows_rating(path)
        with self.assertRaises(WindowsRatingUnsupported):
            write_windows_rating(path, 4)

    def test_catalog_syncs_explorer_rating_without_sidecar_or_stale_warnings(self):
        jpg = self._photo("IMG_001.JPG")
        raw = self.root / "IMG_001.CR3"
        raw.write_bytes(b"raw-placeholder")
        card = next(c for c in scan_media_fast(self.root).cards if c.label == "IMG_001")
        with Catalog(self.root) as db:
            self.assertEqual(db.reconcile(card), [])
            self.assertEqual(db.apply_to_card(card, "rating", 4), [])
            self.assertEqual(db.get_state(card).rating, 4)
            self.assertEqual(read_windows_rating(jpg), 4)
            self.assertFalse(sidecar_path(jpg).exists())
            self.assertFalse(sidecar_path(raw).exists())

            row = db.db.execute(
                "SELECT size,mtime_ns,fingerprint FROM files WHERE path_key=?",
                (normalized_path(jpg),),
            ).fetchone()
            stat = jpg.stat()
            self.assertEqual((row["size"], row["mtime_ns"]), (stat.st_size, stat.st_mtime_ns))
            self.assertTrue(row["fingerprint"])

            refreshed = next(c for c in scan_media_fast(self.root).cards if c.label == "IMG_001")
            self.assertEqual(db.reconcile(refreshed), [])

            db.apply_to_card(card, "rating", 3)
            db.set_field(card, "rating", 5, jpg)
            self.assertEqual(read_windows_rating(jpg), 5)
            self.assertFalse(sidecar_path(jpg).exists())
            db.clear_file_override(card, "rating", jpg)
            self.assertEqual(read_windows_rating(jpg), 3)

            db.apply_to_card(card, "flag", "keep")
            self.assertTrue(sidecar_path(jpg).exists())
            self.assertEqual(read_xmp(jpg).flag, "keep")
            self.assertEqual(read_xmp(jpg).rating, 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
