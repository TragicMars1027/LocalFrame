import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

import updater


def make_update_zip(path, *, wrapper="", include_data=False, version="1.0.1", author="TragicMars"):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(wrapper + "LocalFrame.exe", b"new-exe")
        zf.writestr(wrapper + "_internal/runtime.txt", b"new-runtime")
        zf.writestr(wrapper + "_internal/models/det_10g.onnx", b"model")
        zf.writestr(wrapper + "update.json", json.dumps({"app": "LocalFrame", "version": version, "author": author}))
        if include_data:
            zf.writestr(wrapper + "LocalFrameData/faces/faces.sqlite3", b"must-not-extract")


class UpdaterTests(unittest.TestCase):
    def test_version_tuple_orders_release_versions(self):
        self.assertEqual(updater.version_tuple("v1.0.3"), (1, 0, 3))
        self.assertGreater(updater.version_tuple("1.0.3"), updater.version_tuple("1.0.2"))
        self.assertEqual(updater.version_tuple("未知版本"), ())

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def test_inspect_and_stage_never_extract_data(self):
        package = self.base / "LocalFrame-update.zip"
        make_update_zip(package, include_data=True)
        info = updater.inspect_update_package(package)
        self.assertEqual(info.version, "1.0.1")
        self.assertEqual(info.author, "TragicMars")
        self.assertGreater(info.payload_bytes, 0)
        events = []
        staged = updater.stage_update_package(
            package, self.base / "stage",
            progress=lambda done, total, relative: events.append((done, total, relative)))
        self.assertTrue(events)
        self.assertEqual(events[-1][0], events[-1][1])
        self.assertEqual(events[-1][0], info.payload_bytes)
        self.assertTrue((staged.stage_dir / "LocalFrame.exe").is_file())
        self.assertEqual((staged.stage_dir / "_internal" / "runtime.txt").read_bytes(), b"new-runtime")
        self.assertFalse((staged.stage_dir / "LocalFrameData").exists())
        self.assertFalse(list(staged.stage_dir.rglob("faces.sqlite3")))

    def test_inspect_wrapped_zip_and_rejects_bad_package(self):
        wrapped = self.base / "wrapped.zip"
        make_update_zip(wrapped, wrapper="LocalFrame/")
        info = updater.inspect_update_package(wrapped)
        self.assertEqual(info.prefix, "LocalFrame/")

        bad = self.base / "bad.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("readme.txt", "not an update")
        with self.assertRaises(updater.UpdatePackageError):
            updater.inspect_update_package(bad)

    def test_rejects_path_traversal_in_package(self):
        package = self.base / "evil.zip"
        with zipfile.ZipFile(package, "w") as zf:
            zf.writestr("LocalFrame.exe", b"exe")
            zf.writestr("_internal/../../evil.txt", b"bad")
        with self.assertRaises(updater.UpdatePackageError):
            updater.inspect_update_package(package)

    @unittest.skipUnless(os.name == "nt", "PowerShell helper runs on Windows")
    def test_helper_swaps_payload_and_preserves_localframedata(self):
        target = self.base / "LocalFrame"
        (target / "_internal").mkdir(parents=True)
        (target / "LocalFrame.exe").write_bytes(b"old-exe")
        (target / "_internal" / "old.txt").write_bytes(b"old-runtime")
        data_file = target / "LocalFrameData" / "faces" / "faces.sqlite3"
        data_file.parent.mkdir(parents=True)
        data_file.write_bytes(b"precious-face-data")
        prefs = target / "LocalFrameData" / "preferences.ini"
        prefs.write_text("theme=dark\n", encoding="utf-8")

        work = target / ".localframe-update-test"
        package = self.base / "update.zip"
        make_update_zip(package)
        staged = updater.stage_update_package(package, work)
        backup = target / ".localframe-update-backup-test"
        log = self.base / "update.log"
        script = self.base / "apply.ps1"
        script.write_text(
            updater.build_update_script(staged.stage_dir, target, 999999, backup, log),
            encoding="utf-8-sig")
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(script), "-NoStart"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual((target / "LocalFrame.exe").read_bytes(), b"new-exe")
        self.assertEqual((target / "_internal" / "runtime.txt").read_bytes(), b"new-runtime")
        self.assertFalse((target / "_internal" / "old.txt").exists())
        self.assertEqual(data_file.read_bytes(), b"precious-face-data")
        self.assertEqual(prefs.read_text(encoding="utf-8"), "theme=dark\n")
        self.assertFalse(backup.exists())
        self.assertFalse(work.exists())
        self.assertIn("Update finished", log.read_text(encoding="utf-8-sig"))
        progress = log.with_suffix(".progress")
        self.assertTrue(progress.exists())
        self.assertIn("100|更新完成", progress.read_text(encoding="utf-8-sig"))

    @unittest.skipUnless(os.name == "nt", "PowerShell helper runs on Windows")
    def test_launch_helper_keeps_powershell_running_without_console(self):
        from unittest.mock import patch

        target = self.base / "app"
        (target / "_internal").mkdir(parents=True)
        (target / "LocalFrame.exe").write_bytes(b"old-exe")
        stage = self.base / "work" / "payload"
        (stage / "_internal").mkdir(parents=True)
        (stage / "LocalFrame.exe").write_bytes(b"new-exe")
        info = updater.UpdateInfo(self.base / "update.zip", "", "1.0.2", "TragicMars", 2)
        staged = updater.StagedUpdate(stage, self.base / "work", info)
        with patch.object(updater.subprocess, "Popen") as popen:
            plan = updater.launch_update_helper(staged, target, 12345)
        popen.assert_called_once()
        args = popen.call_args.args[0]
        flags = popen.call_args.kwargs["creationflags"]
        self.assertIn("-Sta", args)
        self.assertNotIn("-WindowStyle", args)
        self.assertFalse(flags & getattr(subprocess, "DETACHED_PROCESS", 0))
        self.assertTrue(flags & getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertTrue(plan.progress_path and plan.progress_path.parent.exists())

    @unittest.skipUnless(os.name == "nt", "PowerShell helper runs on Windows")
    def test_helper_missing_payload_leaves_existing_install_alone(self):
        target = self.base / "LocalFrame"
        (target / "_internal").mkdir(parents=True)
        (target / "LocalFrame.exe").write_bytes(b"old-exe")
        (target / "_internal" / "old.txt").write_bytes(b"old-runtime")
        stage = self.base / "payload"
        stage.mkdir()
        backup = target / ".localframe-update-backup-test"
        log = self.base / "update.log"
        script = self.base / "apply.ps1"
        script.write_text(
            updater.build_update_script(stage, target, 999999, backup, log),
            encoding="utf-8-sig")
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(script), "-NoStart"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 2)
        self.assertEqual((target / "LocalFrame.exe").read_bytes(), b"old-exe")
        self.assertEqual((target / "_internal" / "old.txt").read_bytes(), b"old-runtime")


if __name__ == "__main__":
    unittest.main()
