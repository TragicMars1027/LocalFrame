"""Model-free regression tests: python -m unittest -v test_face_groups"""
import math
import struct
import tempfile
import unittest
import os
from pathlib import Path
from unittest.mock import Mock, patch

from face_groups import Detection, FACE_MODEL_ID, FaceEngine, FaceLibrary, face_detection_source, orient_face_box


class FaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        from app_storage import data_root
        import app_storage
        self.data_temp=tempfile.TemporaryDirectory(); self.addCleanup(self.data_temp.cleanup)
        self.storage_patch=patch("app_storage.data_root",return_value=Path(self.data_temp.name))
        self.storage_patch.start(); self.addCleanup(self.storage_patch.stop)
        self.lib = self.enterContext(FaceLibrary(self.root))
        self.rows = {}
        self.engine = Mock(spec=FaceEngine)
        self.engine.model_id = FACE_MODEL_ID
        self.engine.dimension = 2
        self.engine.detect.side_effect = lambda path: self.rows[path.name]

    def photo(self, name, *vectors):
        p = self.root / name
        p.write_bytes(b"image")
        self.rows[name] = [Detection((20*i, 3, 15, 14), v) for i, v in enumerate(vectors)]
        return p

    def scan(self, *paths, **kwargs):
        return self.lib.scan(paths, self.engine, **kwargs)

    def test_same_stem_jpg_is_detection_proxy_for_raw(self):
        raw = self.root / "IMG_0001.CR3"
        jpg = self.root / "IMG_0001.JPG"
        raw.write_bytes(b"raw")
        jpg.write_bytes(b"jpg")

        self.assertEqual(face_detection_source(raw), jpg)
        self.assertEqual(face_detection_source(jpg), jpg)
        self.assertEqual(face_detection_source(self.root / "missing.NEF"), self.root / "missing.NEF")

    def test_family_and_idempotence(self):
        a = self.photo("合照.jpg", (1, 0), (0, 1))
        b = self.photo("another.jpg", (0, 2), (2, 0))
        empty = self.photo("sky.jpg")
        self.assertEqual(self.scan(a, b, empty).scanned, 3)
        groups = self.lib.groups()
        self.assertEqual([(g.name, g.face_count, g.photo_count) for g in groups], [(None, 2, 2)]*2)
        old = self.lib.members(groups[0].id)
        self.assertEqual({m.bbox[0] for m in old}, {0, 20})
        self.assertEqual(self.scan(a.name, b, empty).skipped, 3)
        self.assertEqual(self.lib.members(groups[0].id), old)
        self.assertEqual(self.engine.detect.call_count, 3)

    def test_manual_face_can_be_named_without_embedding(self):
        face_id = self.lib.add_manual_face("manual.jpg", self.root / "manual.jpg", (8, 6, 40, 36))
        result = self.lib.label_face_and_match(face_id, "手动人物")
        self.assertEqual(result["name"], "手动人物")
        boxes = self.lib.photo_face_boxes("manual.jpg")
        self.assertEqual(len(boxes), 1)
        self.assertEqual(boxes[0]["face_id"], face_id)
        self.assertEqual(self.lib.named_path_map()["manual.jpg"], ["手动人物"])

    def test_manual_name_reuses_existing_same_name_group(self):
        first_id = self.lib.add_manual_face("first.jpg", self.root / "first.jpg", (8, 6, 40, 36))
        first = self.lib.label_face_and_match(first_id, "林小满")

        second_id = self.lib.add_manual_face("second.jpg", self.root / "second.jpg", (10, 8, 36, 34))
        second = self.lib.label_face_and_match(second_id, " 林小满 ")

        self.assertEqual(second["group_id"], first["group_id"])
        self.assertEqual(second["name"], "林小满")
        named = self.lib.named_groups()
        self.assertEqual(len(named), 1)
        self.assertEqual(named[0][1], "林小满")
        self.assertEqual(named[0][2], 2)

    def test_same_name_lookup_normalizes_fullwidth_space_and_ascii_case(self):
        first_id = self.lib.add_manual_face("first.jpg", self.root / "first.jpg", (8, 6, 40, 36))
        first = self.lib.label_face_and_match(first_id, "林小满")
        second_id = self.lib.add_manual_face("second.jpg", self.root / "second.jpg", (10, 8, 36, 34))
        second = self.lib.label_face_and_match(second_id, "林小满　")
        self.assertEqual(second["group_id"], first["group_id"])

        alice_id = self.lib.add_manual_face("alice.jpg", self.root / "alice.jpg", (9, 7, 38, 35))
        alice = self.lib.label_face_and_match(alice_id, "Alice")
        again_id = self.lib.add_manual_face("alice2.jpg", self.root / "alice2.jpg", (9, 7, 38, 35))
        again = self.lib.label_face_and_match(again_id, "  alice  ")
        self.assertEqual(again["group_id"], alice["group_id"])
        names = sorted(name for _id, name, _count in self.lib.named_groups())
        self.assertEqual(names.count("林小满"), 1)
        self.assertEqual(sum(1 for name in names if name.casefold() == "alice"), 1)

    def test_blank_name_deletes_face_box_and_does_not_redetect(self):
        path = self.root / "manual.jpg"
        path.write_bytes(b"image")
        face_id = self.lib.add_manual_face("manual.jpg", path, (8, 6, 40, 36))
        result = self.lib.label_face_and_match(face_id, "   ")

        self.assertTrue(result["deleted"])
        self.assertEqual(self.lib.photo_face_boxes("manual.jpg"), [])
        self.assertEqual(self.lib.groups(), [])
        self.assertTrue(path.exists())
        boxes = self.lib.ensure_photo_faces(
            "manual.jpg", path, [Detection((1, 2, 10, 10), (1.0, 0.0))]
        )
        self.assertEqual(boxes, [])

    def test_deleting_one_face_keeps_siblings_and_prunes_its_group(self):
        path = self.root / "pair.jpg"
        path.write_bytes(b"image")
        first_id = self.lib.add_manual_face("pair.jpg", path, (4, 4, 20, 20))
        second_id = self.lib.add_manual_face("pair.jpg", path, (40, 4, 20, 20))
        self.lib.label_face_and_match(first_id, "甲")
        self.lib.label_face_and_match(second_id, "乙")

        self.lib.delete_face(first_id)

        boxes = self.lib.photo_face_boxes("pair.jpg")
        self.assertEqual([box["face_id"] for box in boxes], [second_id])
        self.assertEqual([name for _id, name, _count in self.lib.named_groups()], ["乙"])
        self.assertTrue(path.exists())

    def test_locked_group_photos_skip_rescan_recognition(self):
        path = self.photo("locked.jpg", (1, 0))
        self.scan(path)
        group_id = self.lib.groups()[0].id
        self.lib.rename(group_id, "已锁定")
        self.lib.set_locked(group_id, True)
        self.assertEqual(self.engine.detect.call_count, 1)

        report = self.scan(path)
        self.assertEqual(report.skipped, 1)
        self.assertEqual(report.scanned, 0)
        self.assertEqual(self.engine.detect.call_count, 1)

    def test_named_threshold(self):
        self.scan(self.photo("a", (1, 0, 0)))
        gid = self.lib.groups()[0].id
        self.lib.rename(gid, " Ada ")
        def probe(name, vector):
            return self.photo(name, vector)
        # 已命名分组阈值 0.52，未命名 0.56；每一维相互错开，互不干扰。
        self.scan(probe("high", (.54, .8417, 0)),
                  probe("low", (0, .40, .9165)),
                  probe("low2", (0, .41, .9121)))
        named, unknown = self.lib.groups()
        self.assertEqual((named.name, named.face_count), ("Ada", 2))
        self.assertEqual((unknown.name, unknown.face_count), (None, 2))

    def test_label_face_propagates_to_similar_unknown_groups_once_per_photo(self):
        self.scan(
            self.photo("seed.jpg", (1, 0, 0)),
            self.photo("match.jpg", (.54, .8417, 0)),
            self.photo("same-photo-a.jpg", (.55, .8352, 0), (.545, .8384, 0)),
            self.photo("stranger.jpg", (0, 0, 1)),
        )
        seed_key = FaceLibrary.relative_key(self.root, self.root / "seed.jpg")
        seed_face = self.lib.photo_face_boxes(seed_key)[0]["face_id"]

        result = self.lib.label_face_and_match(seed_face, "小明")

        self.assertEqual(result["name"], "小明")
        # match.jpg 与 same-photo-a.jpg 各取一个最相似人脸；同一张照片不重复归入。
        self.assertEqual(result["auto_matched"], 2)
        target = self.lib.db.execute(
            "SELECT id FROM people WHERE name='小明'"
        ).fetchone()[0]
        target_paths = {
            row[0] for row in self.lib.db.execute(
                "SELECT DISTINCT path FROM faces WHERE person=?", (target,)
            )
        }
        self.assertEqual(len(target_paths), 3)
        self.assertNotIn("stranger.jpg", target_paths)
        self.assertEqual(self.lib.named_path_map()[seed_key], ["小明"])
        self.assertEqual([(name, count) for _id, name, count in self.lib.named_groups()], [("小明", 3)])

    def test_head_scratcher_joins_best_group_instead_of_splitting(self):
        self.scan(self.photo("both", (1, 0), (0, 1)))
        for g in self.lib.groups():
            self.lib.rename(g.id, str(g.id))
        # 与两组都几乎等距：并入得分最高的组，而不是再新建一组。
        self.scan(self.photo("unclear", (1, 1)))
        self.assertEqual(sorted(g.face_count for g in self.lib.groups()), [1, 2])
        # 与任何组都不像的人仍应得到自己的新组。
        self.scan(self.photo("stranger", (-1, 0)))
        self.assertEqual(sorted(g.face_count for g in self.lib.groups()), [1, 1, 2])

    def test_clothing_boosts_borderline_face_into_group(self):
        outfit = (1.0, 0.0) + (0.0,) * 190
        other = (0.0, 1.0) + (0.0,) * 190
        p = self.root / "first.jpg"; p.write_bytes(b"image")
        self.rows[p.name] = [Detection((5, 5, 20, 20), (1, 0), outfit)]
        self.scan(p)
        # 0.54 低于未命名阈值 0.56，但仍在硬下限 0.52 之上，衣服可小幅辅助。
        contact = .54, math.sqrt(1 - .54**2)
        plainly = self.root / "plain.jpg"; plainly.write_bytes(b"image")
        self.rows[plainly.name] = [Detection((5, 5, 20, 20), contact, other)]
        self.scan(plainly)
        self.assertEqual([g.face_count for g in self.lib.groups()], [1, 1])
        # 同样的脸配上与第一张相同的衣服：加分后并入原组。
        dressed = self.root / "dressed.jpg"; dressed.write_bytes(b"image")
        self.rows[dressed.name] = [Detection((5, 5, 20, 20), contact, outfit)]
        self.scan(dressed)
        groups = self.lib.groups()
        self.assertEqual(sorted(g.face_count for g in groups), [1, 2])
        # 衣服特征已写入库：重新打开后仍在。
        with FaceLibrary(self.root) as reopened:
            stored = {r[0] for r in reopened.db.execute("SELECT clothing IS NOT NULL FROM faces")}
            self.assertEqual(stored, {1})

    def test_clothing_cannot_bridge_faces_below_floor(self):
        outfit = (1.0, 0.0) + (0.0,) * 190
        p = self.root / "first.jpg"; p.write_bytes(b"image")
        self.rows[p.name] = [Detection((5, 5, 20, 20), (1, 0), outfit)]
        self.scan(p)
        # 0.45 明显低于人脸硬下限：即使衣服完全一样也不能合并不同的人。
        contact = .45, math.sqrt(1 - .45**2)
        other = self.root / "other-person.jpg"; other.write_bytes(b"image")
        self.rows[other.name] = [Detection((5, 5, 20, 20), contact, outfit)]
        self.scan(other)
        self.assertEqual([g.face_count for g in self.lib.groups()], [1, 1])

    def test_scan_does_not_chain_different_people_through_bridge_face(self):
        self.scan(self.photo("a.jpg", (1, 0, 0)))
        self.scan(self.photo("b.jpg", (.6, .8, 0)))
        # c 只像 b（0.60），并不像 a（0.36）。按组质心比较，c 不应被串进 a+b 组。
        self.scan(self.photo("c.jpg", (.36, .48, .8)))
        self.assertEqual(sorted(g.face_count for g in self.lib.groups()), [1, 2])

    def test_exif_orientation_is_left_to_display_layer(self):
        from PIL import Image
        path = self.root / "rotated.jpg"
        image = Image.new("RGB", (40, 20), (255, 0, 0))
        for x in range(20):
            image.putpixel((x, 0), (0, 0, 255))
        exif = Image.Exif(); exif[274] = 6
        image.save(path, exif=exif)
        engine = FaceEngine("unused", "unused")
        engine.cv, engine.np = __import__("cv2"), __import__("numpy")
        decoded = engine._decode(path)
        # 必须保留文件存储像素的 20 高 x 40 宽；不能自动转成 40 高 x 20 宽。
        self.assertEqual(decoded.shape[:2], (20, 40))

    def test_coalesce_merges_fragments_and_keeps_strangers(self):
        # 0.555 相似：扫描时（阈值 0.56）分成两组，合并阈值 0.55 下应归为一组。
        self.scan(self.photo("a.jpg", (1, 0)))
        self.scan(self.photo("b.jpg", (.555, .83185)))
        self.scan(self.photo("c.jpg", (-1, 0)))
        self.assertEqual(len(self.lib.groups()), 3)
        self.assertEqual(self.lib.coalesce(), 1)
        groups = self.lib.groups()
        self.assertEqual(sorted(g.face_count for g in groups), [1, 2])
        self.assertEqual(self.lib.coalesce(), 0)

    def test_coalesce_respects_manual_groups(self):
        self.scan(self.photo("one.jpg", (1, 0)))
        gid = self.lib.groups()[0].id
        self.lib.rename(gid, "本人")
        # 0.35 像本人（低于已命名阈值 0.52）→ 单起一组；再加一张 0.927 相似的脸，
        # coalesce 应把整个碎片组并入「本人」。
        self.scan(self.photo("two.jpg", (.35, .9367)))
        self.scan(self.photo("three.jpg", (.75, .66)))
        self.assertEqual(len(self.lib.groups()), 2)
        self.assertEqual(self.lib.coalesce(), 1)
        self.assertEqual([(g.name, g.face_count) for g in self.lib.groups()], [("本人", 3)])
        # 手动拆出的组不会被再次自动合并回去。
        chosen = self.lib.members(gid)[1]
        self.lib.split(gid, [chosen.id], "拆出")
        self.assertEqual(len(self.lib.groups()), 2)
        self.assertEqual(self.lib.coalesce(), 0)
        self.assertEqual(len(self.lib.groups()), 2)

    def test_coalesce_never_merges_faces_from_the_same_photo(self):
        lib = FaceLibrary(self.root, unknown_threshold=0.99)
        self.addCleanup(lib.close)
        both = self.photo("pair.jpg", (0, 1), (0, 1))
        self.assertEqual(lib.scan([both], self.engine).scanned, 1)
        self.assertEqual(len(lib.groups()), 2)
        self.assertEqual(lib.coalesce(), 0)
        self.assertEqual(len(lib.groups()), 2)

    def test_old_library_format_is_migrated(self):
        import sqlite3
        from app_storage import root_data_dir
        with tempfile.TemporaryDirectory() as data_dir, patch("app_storage.data_root", return_value=Path(data_dir)):
            folder = root_data_dir("faces", self.root)
            folder.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(folder / "faces.sqlite3")
            try:
                con.executescript("""
                    CREATE TABLE photos(path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER);
                    CREATE TABLE people(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT);
                    CREATE TABLE faces(id INTEGER PRIMARY KEY AUTOINCREMENT, person INTEGER NOT NULL,
                        path TEXT NOT NULL, x INTEGER, y INTEGER, w INTEGER, h INTEGER, feature BLOB NOT NULL);
                    INSERT INTO photos VALUES('old.jpg', 3, 1);
                    INSERT INTO people(name) VALUES(NULL);
                """)
                con.execute("INSERT INTO faces(person,path,x,y,w,h,feature) VALUES(1,'old.jpg',1,1,8,8,?)",
                            (struct.pack("<2f", 1.0, 0.0),))
                con.commit()
            finally:
                con.close()
            with FaceLibrary(self.root) as lib:
                self.assertEqual([g.face_count for g in lib.groups()], [1])
                self.assertIn("clothing", {row[1] for row in lib.db.execute("PRAGMA table_info(faces)")})
                self.assertIn("locked", {row[1] for row in lib.db.execute("PRAGMA table_info(people)")})
                self.assertEqual(lib.coalesce(), 0)

    def test_manual_changes_persist(self):
        p = self.photo("friend", (1, 0))
        self.scan(self.photo("both", (1, 0), (0, 1)), p)
        a, b = self.lib.groups()
        self.lib.rename(a.id, "A")
        self.lib.merge(b.id, a.id)
        g, = self.lib.groups()
        self.assertEqual((g.face_count, g.photo_count), (3, 2))
        chosen = self.lib.members(a.id)[1]
        with self.assertRaises(ValueError):
            self.lib.split(a.id, [chosen.id, -2])
        other = self.lib.split(a.id, [chosen.id], "B")
        with FaceLibrary(self.root) as reopened:
            self.assertEqual([(g.name, g.face_count) for g in reopened.groups()], [("A", 2), ("B", 1)])
            self.assertEqual(reopened.members(other)[0].id, chosen.id)

    def test_move_selected_faces_to_named_group_keeps_source_when_nonempty(self):
        self.scan(
            self.photo("pair.jpg", (1, 0), (0, 1)),
            self.photo("same-b.jpg", (0, 1)),
        )
        groups = self.lib.groups()
        target = next(g for g in groups if g.face_count == 1)
        source = next(g for g in groups if g.face_count == 2)
        source_face = self.lib.members(source.id)[0]

        # Unnamed groups cannot be explicit move destinations.
        with self.assertRaisesRegex(ValueError, "尚未命名"):
            self.lib.move_faces([source_face.id], target.id, source.id)
        self.assertEqual(
            [g.face_count for g in self.lib.groups()], [1, 2]
        )

        self.lib.rename(target.id, "甲")
        moved = self.lib.move_faces([source_face.id], target.id, source.id)
        self.assertEqual(moved, 1)

        updated = {g.id: g for g in self.lib.groups()}
        self.assertEqual(set(updated), {target.id, source.id})
        self.assertEqual(updated[target.id].name, "甲")
        self.assertEqual(updated[target.id].face_count, 2)
        self.assertEqual(updated[target.id].photo_count, 1)
        self.assertEqual(updated[source.id].face_count, 1)
        locked = dict(self.lib.db.execute("SELECT id,locked FROM people"))
        self.assertEqual(locked[target.id], 1)
        self.assertEqual(locked[source.id], 1)
        self.assertTrue((self.root / "pair.jpg").exists())

    def test_move_all_selected_faces_removes_empty_source_without_disk_delete(self):
        self.scan(
            self.photo("pair.jpg", (1, 0), (0, 1)),
            self.photo("again.jpg", (1, 0)),
        )
        groups = self.lib.groups()
        target = max(groups, key=lambda g: g.face_count)
        source = min(groups, key=lambda g: g.face_count)
        self.lib.rename(target.id, "甲")
        source_ids = [m.id for m in self.lib.members(source.id)]

        self.lib.move_faces(source_ids, target.id, source.id)

        remaining = self.lib.groups()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0].id, target.id)
        self.assertEqual((remaining[0].face_count, remaining[0].photo_count), (3, 2))
        self.assertTrue((self.root / "pair.jpg").exists())
        self.assertTrue((self.root / "again.jpg").exists())

    def test_delete_group_removes_local_faces_but_not_photos_or_files(self):
        first = self.photo("a.jpg", (1, 0))
        second = self.photo("b.jpg", (0, 1))
        self.scan(first, second)
        groups = self.lib.groups()
        self.assertEqual(len(groups), 2)
        target = groups[0]
        member_ids = {m.id for m in self.lib.members(target.id)}

        deleted = self.lib.delete_group(target.id)

        self.assertEqual(deleted, target.face_count)
        remaining = self.lib.groups()
        self.assertEqual([g.id for g in remaining], [g.id for g in groups if g.id != target.id])
        self.assertEqual(
            self.lib.db.execute("SELECT COUNT(*) FROM faces WHERE person=?", (target.id,)).fetchone()[0],
            0,
        )
        self.assertIsNone(
            self.lib.db.execute("SELECT 1 FROM people WHERE id=?", (target.id,)).fetchone()
        )
        # Scan-state and original files remain; deletion is only the face index/group.
        self.assertEqual(
            self.lib.db.execute("SELECT path FROM photos ORDER BY path").fetchall(),
            [("a.jpg",), ("b.jpg",)],
        )
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
        self.assertTrue(all(
            self.lib.db.execute("SELECT 1 FROM faces WHERE id=?", (face_id,)).fetchone() is None
            for face_id in member_ids
        ))
        with self.assertRaisesRegex(ValueError, "人物分组不存在"):
            self.lib.delete_group(target.id)

    def test_cancel_retains_missing_until_complete(self):
        a = self.photo("removed", (1, 0))
        b = self.photo("kept", (0, 1))
        self.scan(a, b)
        a.unlink()
        fresh = self.photo("fresh", (-1, 0))
        report = self.scan(fresh, cancel=lambda: self.engine.detect.call_count >= 3)
        self.assertTrue(report.cancelled)
        self.assertEqual((report.scanned, report.removed), (0, 0))
        self.assertEqual(len(self.lib.groups()), 2)
        report = self.scan(fresh)
        self.assertEqual((report.scanned, report.removed), (1, 1))
        self.assertEqual(len(self.lib.groups()), 2)

    def test_bad_replacement_is_atomic_and_retryable(self):
        p = self.photo("pic", (0, 1))
        self.scan(p)
        g, = self.lib.groups()
        p.write_bytes(b"changed image")
        self.rows[p.name].append(Detection((0, 0, 1, 1), (0, 0)))
        report = self.scan(p, self.photo("fine", (-1, 0)))
        self.assertIn(str(p), report.errors)
        self.assertEqual(report.scanned, 1)
        self.assertEqual(len(self.lib.members(g.id)), 1)
        self.rows[p.name] = []
        self.assertEqual(self.scan(p).scanned, 1)
        self.assertEqual(self.lib.members(g.id), [])

    def test_replaced_photo_cannot_be_its_own_identity_anchor(self):
        p = self.photo("same-person.jpg", (1, 0))
        self.scan(p)
        old_group, = self.lib.groups()
        p.write_bytes(b"new pixels with changed mtime/size")
        self.rows[p.name] = [Detection((2, 3, 12, 14), (.70, math.sqrt(1-.70**2)))]
        self.assertEqual(self.scan(p).scanned, 1)
        new_group, = self.lib.groups()
        self.assertIsNone(new_group.name)
        self.assertNotEqual(new_group.id, old_group.id)

    def test_library_isolation_and_paths(self):
        p = self.photo("portrait.jpg", (1, 0))
        self.scan(p)
        other = self.root / "subfolder"
        other.mkdir()
        with FaceLibrary(other) as isolated:
            self.assertFalse(isolated.groups())
            bad = isolated.scan([p, isolated.db_path], self.engine)
            self.assertEqual(len(bad.errors), 2)
            self.assertEqual(self.engine.detect.call_count, 1)
            (other / p.name).write_bytes(b"different")
            isolated.scan([p.name], self.engine)
            isolated.rename(isolated.groups()[0].id, "B")
        self.assertIsNone(self.lib.groups()[0].name)

    def test_empty_on_demand_replace_does_not_wipe_existing_faces(self):
        a = self.photo("合照.jpg", (1, 0))
        self.scan(a)
        key = FaceLibrary.relative_key(self.root, a)
        stamp = tuple(self.lib.db.execute(
            "SELECT size,mtime FROM photos WHERE path=?", (key,)
        ).fetchone())
        self.assertFalse(self.lib._replace(key, stamp, [], only_if_empty=True))
        self.assertEqual(len(self.lib.photo_face_boxes(key)), 1)

    def test_detection_merges_enhanced_pass_and_filters_low_scores(self):
        import cv2
        import numpy as np
        from PIL import Image
        image_path = self.root / "probe.png"
        Image.new("RGB", (640, 640), (18, 18, 18)).save(image_path)

        def empty_outputs():
            return [
                np.zeros((12800, 1), np.float32), np.zeros((3200, 1), np.float32),
                np.zeros((800, 1), np.float32), np.zeros((12800, 4), np.float32),
                np.zeros((3200, 4), np.float32), np.zeros((800, 4), np.float32),
                np.zeros((12800, 10), np.float32), np.zeros((3200, 10), np.float32),
                np.zeros((800, 10), np.float32),
            ]

        class FakeDetector:
            def __init__(self):
                self.calls = 0

            def run(self, _outputs, _feeds):
                self.calls += 1
                if self.calls == 1:
                    return empty_outputs()
                outputs = empty_outputs()
                # stride 32, cell (10, 10), first anchor -> center (320, 320)
                index = (10 * 20 + 10) * 2
                outputs[2][index, 0] = 0.95
                outputs[5][index] = np.array([100, 100, 100, 100], np.float32) / 32
                kp = np.array([[-30, -20], [30, -20], [0, 15],
                               [-20, 35], [20, 35]], np.float32).reshape(-1)
                outputs[8][index] = kp / 32
                # stride 16, cell (26, 26), first anchor -> center (416, 416)
                index = (26 * 40 + 26) * 2
                outputs[1][index, 0] = 0.55
                outputs[4][index] = np.array([16, 16, 16, 16], np.float32) / 16
                kp = np.array([[-8, -5], [8, -5], [0, 4],
                               [-5, 10], [5, 10]], np.float32).reshape(-1)
                outputs[7][index] = kp / 16
                # below threshold
                outputs[0][0, 0] = 0.40
                return outputs

        class FakeRecognizer:
            def run(self, _outputs, _feeds):
                return [np.array([[1.0, 0.0, 0.0]], dtype=np.float32)]

        engine = FaceEngine("unused", "unused")
        engine.cv, engine.np = cv2, np
        engine.detector, engine.recognizer = FakeDetector(), FakeRecognizer()
        detections = engine.detect(image_path)
        self.assertEqual(engine.detector.calls, 2)
        self.assertEqual(len(detections), 2)
        self.assertEqual(detections[0].bbox, (220, 220, 200, 200))
        self.assertEqual(detections[1].bbox, (400, 400, 32, 32))

    def test_model_missing(self):
        with self.assertRaises(FileNotFoundError):
            FaceEngine(self.root / "missing.onnx", self.root / "other.onnx").load()

    def test_model_bytes_workaround_for_unicode_paths(self):
        import onnxruntime as ort
        detector = self.root / "中文" / "face_detection.onnx"
        detector.parent.mkdir()
        detector.write_bytes(b"onnx")
        recognizer = self.root / "识别.onnx"
        recognizer.write_bytes(b"onnx")
        engine = FaceEngine(detector, recognizer)
        paths = []
        class FakeSession:
            def get_inputs(self):
                return [Mock(name="input.1")]

        def create(path, *args, **kwargs):
            self.assertTrue(Path(path).is_file())
            self.assertTrue(str(path).isascii())
            paths.append(str(path))
            return FakeSession()
        with patch.object(ort, "InferenceSession", side_effect=create):
            engine.load()
            self.assertIsNotNone(engine.detector)
            self.assertIsNotNone(engine.recognizer)
        self.assertEqual(len(paths), 2)
        self.assertEqual(Path(paths[0]).parent, Path(paths[1]).parent)
        self.assertFalse(Path(paths[0]).exists())

    def test_manual_feature_matches_other_photos_on_label(self):
        p = self.root / "manual.jpg"
        p.write_bytes(b"image")
        self.scan(self.photo("other.jpg", (.98, .199)))
        face_id = self.lib.add_manual_face(
            "manual.jpg", p, (8, 6, 40, 36),
            feature=(1, 0), model=FACE_MODEL_ID,
        )
        result = self.lib.label_face_and_match(face_id, "甲")
        self.assertEqual(result["auto_matched"], 1)
        group_id = result["group_id"]
        paths = {
            row[0] for row in self.lib.db.execute(
                "SELECT path FROM faces WHERE person=?", (group_id,)
            )
        }
        self.assertEqual(paths, {"manual.jpg", "other.jpg"})

    def test_model_upgrade_rescans_and_preserves_named_and_manual_boxes(self):
        p = self.photo("a.jpg", (1, 0))
        self.scan(p)
        self.lib.rename(self.lib.groups()[0].id, "甲")
        manual_id = self.lib.add_manual_face(
            "a.jpg", p, (50, 60, 40, 40),
            feature=(1, 0), model=FACE_MODEL_ID,
        )
        manual_person = self.lib.db.execute(
            "SELECT person FROM faces WHERE id=?", (manual_id,)
        ).fetchone()[0]
        self.lib.db.execute("UPDATE photos SET model='old_model' WHERE path='a.jpg'")
        self.lib.db.commit()
        self.engine.model_id = "new_model"
        # The detector moved the box slightly; IoU keeps the existing group name.
        self.rows["a.jpg"] = [Detection((2, 4, 16, 15), (1, 0))]
        report = self.scan(p)
        self.assertEqual(report.scanned, 1)
        named = next(g for g in self.lib.groups() if g.name == "甲")
        self.assertEqual(named.face_count, 1)
        manual = self.lib.db.execute(
            "SELECT person, manual FROM faces WHERE path='a.jpg' AND manual=1"
        ).fetchone()
        self.assertEqual(tuple(manual), (manual_person, 1))

    def test_orient_face_box_inverse_round_trip_for_every_exif_orientation(self):
        raw_w, raw_h = 200, 120
        raw_box = (12, 18, 44, 36)
        for orientation in range(1, 9):
            display = orient_face_box(raw_box, raw_w, raw_h, orientation)
            back = orient_face_box(display, raw_w, raw_h, orientation, inverse=True)
            self.assertAlmostEqual(back[0], raw_box[0], places=5)
            self.assertAlmostEqual(back[1], raw_box[1], places=5)
            self.assertAlmostEqual(back[2], raw_box[2], places=5)
            self.assertAlmostEqual(back[3], raw_box[3], places=5)

    def test_detect_runs_on_upright_image_and_returns_raw_stored_box(self):
        import cv2
        import numpy as np
        engine = FaceEngine("unused", "unused")
        engine.cv, engine.np = cv2, np
        engine.detector, engine.recognizer = object(), object()
        upright = np.zeros((40, 20, 3), np.uint8)  # display 20x40 from raw 40x20 EXIF=6
        seen = []

        def probe(image):
            seen.append(image.shape)
            return [(2, 4, 8, 16, 0.9,
                     np.array([[4, 8], [6, 8], [5, 10], [4, 12], [6, 12]], np.float32))]

        engine._detect_probe = probe
        engine._embed_crop = lambda crop: np.array([1.0, 0.0], np.float32)
        with patch("face_groups.decode_upright_image", return_value=(upright, 6, (40, 20))):
            detections = engine.detect("fake.jpg")
        self.assertEqual(seen[0], (40, 20, 3))
        self.assertEqual(len(detections), 1)
        # Display box (2,4,8,16) through inverse orientation 6 -> raw box (4,10,16,8).
        self.assertEqual(detections[0].bbox, (4, 10, 16, 8))

    def test_reset_clears_all_scan_marks_and_reprocesses_every_photo(self):
        path = self.photo("a.jpg", (1, 0))
        other = self.photo("b.jpg", (0, 1))
        self.scan(path, other)
        self.assertEqual(len(self.lib.groups()), 2)

        self.lib.reset()

        for table in ("photos", "photo_overrides", "faces", "people"):
            self.assertEqual(
                self.lib.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0],
                0,
                table,
            )
        self.assertTrue(path.exists())
        self.engine.detect.reset_mock()
        report = self.scan(path, other)
        self.assertEqual((report.scanned, report.skipped), (2, 0))
        self.assertEqual(self.engine.detect.call_count, 2)
        self.assertEqual(len(self.lib.groups()), 2)

    def test_reset_and_rescan_leave_locked_groups_untouched(self):
        locked_path = self.photo("locked.jpg", (1, 0))
        other_path = self.photo("other.jpg", (0, 1))
        self.scan(locked_path, other_path)
        groups = {g.id for g in self.lib.groups()}
        locked_id = next(g.id for g in self.lib.groups()
                         if self.lib.members(g.id)[0].path.endswith("locked.jpg"))
        other_id = next(gid for gid in groups if gid != locked_id)
        self.lib.set_locked(locked_id, True)
        locked_before = self.lib.members(locked_id)

        self.lib.reset()

        remaining = self.lib.groups()
        self.assertEqual([(g.id, g.face_count, bool(g.locked)) for g in remaining],
                         [(locked_id, 1, True)])
        self.assertEqual(self.lib.members(locked_id), locked_before)
        self.assertEqual(self.lib.photo_face_boxes("other.jpg"), [])
        self.assertEqual(
            [row[0] for row in self.lib.db.execute("SELECT path FROM photos")],
            ["locked.jpg"],
        )

        # A new photo of the same person must not be attached to the locked group,
        # and coalesce must not fold it into the locked group either.
        same_path = self.photo("same.jpg", (1, 0))
        self.engine.detect.reset_mock()
        report = self.lib.scan(
            [locked_path, other_path, same_path], self.engine, preserve_locked=True
        )
        self.assertEqual((report.scanned, report.skipped), (2, 1))
        self.assertEqual(
            sorted(Path(call.args[0]).name for call in self.engine.detect.call_args_list),
            ["other.jpg", "same.jpg"],
        )
        self.lib.coalesce(preserve_locked=True)
        after = {g.id: g for g in self.lib.groups()}
        self.assertIn(locked_id, after)
        self.assertEqual(after[locked_id].face_count, 1)
        self.assertEqual(self.lib.members(locked_id), locked_before)
        self.assertEqual(len(after), 3)
        self.assertNotIn(other_id, after)

        # Unlocking means the next explicit reset rebuilds from scratch again.
        self.lib.set_locked(locked_id, False)
        self.lib.reset()
        self.assertEqual(self.lib.groups(), [])
        self.assertEqual(self.lib.db.execute("SELECT COUNT(*) FROM photos").fetchone()[0], 0)

    def test_delete_all_groups_clears_only_unlocked_groups_and_keeps_files(self):
        path = self.photo("a.jpg", (1, 0))
        locked_path = self.photo("b.jpg", (0, 1))
        self.scan(path, locked_path)
        groups = self.lib.groups()
        locked_id = next(g.id for g in groups
                         if self.lib.members(g.id)[0].path.endswith("b.jpg"))
        unlocked_id = next(g.id for g in groups if g.id != locked_id)
        self.lib.set_locked(locked_id, True)
        locked_before = self.lib.members(locked_id)
        before_faces = self.lib.db.execute("SELECT COUNT(*) FROM faces").fetchone()[0]
        self.assertEqual(before_faces, 2)

        removed = self.lib.delete_all_groups()

        self.assertEqual(removed, {"groups": 1, "faces": 1})
        remaining = self.lib.groups()
        self.assertEqual([(g.id, g.face_count, bool(g.locked)) for g in remaining],
                         [(locked_id, 1, True)])
        self.assertEqual(self.lib.members(locked_id), locked_before)
        self.assertEqual(self.lib.db.execute("SELECT COUNT(*) FROM faces").fetchone()[0], 1)
        self.assertEqual(self.lib.db.execute("SELECT COUNT(*) FROM people").fetchone()[0], 1)
        self.assertNotIn(unlocked_id, [g.id for g in remaining])
        self.assertTrue(path.exists())
        self.assertTrue(locked_path.exists())
        # Cleared unlocked photos stay cleared during an incremental scan until rescan.
        self.assertEqual(
            self.lib.ensure_photo_faces(
                "a.jpg", path, [Detection((1, 1, 10, 10), (1, 0))]
            ),
            [],
        )
        # Rescan keeps the locked group and rebuilds only the unlocked photo.
        self.lib.reset()
        self.engine.detect.reset_mock()
        self.assertEqual(self.scan(path, locked_path).scanned, 1)
        after = {g.id for g in self.lib.groups()}
        self.assertIn(locked_id, after)
        self.assertEqual(self.lib.members(locked_id), locked_before)
        self.assertEqual(len(after), 2)

    def test_model_upgrade_drops_stale_unnamed_groups_before_clustering(self):
        path = self.photo("a.jpg", (1, 0))
        self.scan(path)
        old_gid = self.lib.groups()[0].id
        self.assertIsNone(self.lib.groups()[0].name)
        self.lib.db.execute("UPDATE photos SET model='old_model' WHERE path='a.jpg'")
        self.lib.db.commit()
        self.engine.model_id = "new_model"
        self.rows["a.jpg"] = [Detection((2, 4, 16, 15), (0, 1))]

        self.scan(path)

        groups = self.lib.groups()
        self.assertEqual(len(groups), 1)
        self.assertNotEqual(groups[0].id, old_gid)
        stored = self.lib.db.execute(
            "SELECT feature FROM faces WHERE path='a.jpg'"
        ).fetchone()[0]
        self.assertEqual(struct.unpack("<2f", stored), (0.0, 1.0))

    def test_group_cover_prefers_brightest_face_and_backfills_legacy_rows(self):
        from PIL import Image, ImageDraw
        photo = self.root / "legacy.jpg"
        image = Image.new("RGB", (200, 100), (18, 18, 18))
        ImageDraw.Draw(image).rectangle((120, 10, 170, 60), fill=(235, 235, 235))
        image.save(photo)
        with self.lib.db:
            self.lib.db.execute(
                "INSERT INTO photos(path,size,mtime,model) VALUES('legacy.jpg',1,1,NULL)"
            )
            gid = self.lib.db.execute(
                "INSERT INTO people(name,locked) VALUES('旧人物',1)"
            ).lastrowid
            feature = struct.pack("<2f", 1.0, 0.0)
            # Fingerprint legacy rows written before the brightness column existed.
            self.lib.db.execute(
                "INSERT INTO faces(person,path,x,y,w,h,feature,clothing,manual,brightness) "
                "VALUES(?,?,?,?,?,?,?,NULL,0,NULL)",
                (gid, "legacy.jpg", 10, 10, 50, 50, feature),
            )
            self.lib.db.execute(
                "INSERT INTO faces(person,path,x,y,w,h,feature,clothing,manual,brightness) "
                "VALUES(?,?,?,?,?,?,?,NULL,0,NULL)",
                (gid, "legacy.jpg", 120, 10, 50, 50, feature),
            )

        self.assertEqual(self.lib.backfill_brightness(), 2)
        brightness = dict(self.lib.db.execute(
            "SELECT x, brightness FROM faces WHERE person=? ORDER BY x", (gid,)
        ).fetchall())
        self.assertGreater(brightness[120], brightness[10] + 100)
        cover = self.lib.group_covers()[gid]
        self.assertEqual(cover.bbox[0], 120)
        self.assertIsNone(self.lib.db.execute(
            "SELECT 1 FROM faces WHERE person=? AND brightness IS NULL LIMIT 1", (gid,)
        ).fetchone())


if __name__ == "__main__":
    unittest.main()
