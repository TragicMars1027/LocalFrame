from __future__ import annotations
import tempfile, unittest, os
from pathlib import Path
from archive_core import Catalog, MarkState, scan_media, write_xmp, read_xmp, sidecar_path, normalized_path
from unittest.mock import patch

class ArchiveCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        self.data=tempfile.TemporaryDirectory(); self.addCleanup(self.data.cleanup)
        self.storage_patch=patch("app_storage.data_root",return_value=Path(self.data.name)); self.storage_patch.start(); self.addCleanup(self.storage_patch.stop)
        self.a=self.root/'shoot'; self.a.mkdir(); self.other=self.root/'other'; self.other.mkdir()
        (self.a/'IMG_001.JPG').write_bytes(b'jpeg fake'); (self.a/'IMG_001.CR2').write_bytes(b'raw fake')
        (self.a/'IMG_002.png').write_bytes(b'png fake'); (self.other/'IMG_001.JPG').write_bytes(b'other fake')
    def tearDown(self):self.temp.cleanup()
    def test_group_by_same_directory_and_casefolded_stem(self):
        result=scan_media(self.root); self.assertEqual(result.files_seen,4); self.assertEqual(len(result.cards),3)
        group=next(c for c in result.cards if c.label=='IMG_001'); self.assertEqual({f.path.suffix.lower() for f in group.files},{'.jpg','.cr2'})
        self.assertNotEqual(normalized_path(group.directory),normalized_path(self.other))
    def test_sqlite_and_xmp_roundtrip_and_override(self):
        result=scan_media(self.root); group=next(c for c in result.cards if c.directory==self.a and c.label=='IMG_001')
        with Catalog(self.root) as db:
            db.reconcile(group); db.apply_to_card(group,'rating',4); self.assertEqual(db.get_state(group).rating,4)
            db.set_field(group,'flag','reject',group.files[0].path); state=db.get_state(group,group.files[0].path); self.assertEqual((state.rating,state.flag),(4,'reject'))
            db.apply_to_card(group,'rating',2); state=db.get_state(group,group.files[0].path); self.assertEqual((state.rating,state.flag),(2,'reject'))
        loaded=read_xmp(group.files[0].path); self.assertEqual((loaded.rating,loaded.flag),(2,'reject'))
    def test_sidecar_atomic_portable_roundtrip(self):
        path=self.a/'standalone.png'; path.write_bytes(b'x'); write_xmp(path,MarkState(5,'keep','Miku')); self.assertEqual(read_xmp(path),MarkState(5,'keep','Miku'))
        self.assertTrue(sidecar_path(path).is_file())
    def test_network_path_rejected(self):
        from archive_core import is_network_path; self.assertTrue(is_network_path(r'\\server\share'))
    def test_images_unchanged_when_marks_written(self):
        image=self.a/'IMG_002.png'; before=image.read_bytes(); card=next(c for c in scan_media(self.root).cards if c.label=='IMG_002')
        with Catalog(self.root) as db: db.set_field(card,'rating',3,card.files[0].path)
        self.assertEqual(image.read_bytes(),before)
    def test_migration_adds_fingerprint_column(self):
        root=self.root/'legacy'
        import sqlite3
        appdir=root/'.localframe'; appdir.mkdir(parents=True)
        db=sqlite3.connect(appdir/'catalog.sqlite3'); db.execute('CREATE TABLE files(path_key TEXT PRIMARY KEY,path TEXT NOT NULL,card_key TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,seen_at TEXT NOT NULL)'); db.commit(); db.close()
        with Catalog(root) as catalog:
            columns={row[1] for row in catalog.db.execute('PRAGMA table_info(files)')}
            self.assertIn('fingerprint',columns)
    def test_pre_cancelled_scan_returns_without_files(self):
        import threading
        cancel=threading.Event(); cancel.set(); result=scan_media(self.root,cancel=cancel)
        self.assertEqual(result.files_seen,0); self.assertEqual(result.cards,[])

if __name__=='__main__':unittest.main(verbosity=2)
