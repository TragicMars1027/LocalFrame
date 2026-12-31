"""LocalFrame data placement and non-destructive legacy import."""
from __future__ import annotations

from contextlib import closing
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile

DATA_DIR_NAME = "LocalFrameData"
# Older portable releases kept user data outside the application directory.
# Set LOCALFRAME_LEGACY_DATA_DIR to import such a directory once; unset by default.
_legacy_env = os.environ.get("LOCALFRAME_LEGACY_DATA_DIR")
LEGACY_DATA_DIR = Path(_legacy_env).expanduser() if _legacy_env else None


def application_dir() -> Path:
    """Directory that owns the running portable build (or the source tree in dev)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def default_data_dir() -> Path:
    return application_dir() / DATA_DIR_NAME


DEFAULT_DATA_DIR = default_data_dir()


def _migrate_legacy_default(root: Path) -> None:
    """Copy the old fixed-location data into a new LocalFrameData once; legacy files stay intact."""
    try:
        if root.exists() and any(root.iterdir()):
            return
        legacy = LEGACY_DATA_DIR
        if legacy is None or not legacy.is_dir() or legacy.resolve(strict=False) == root.resolve(strict=False):
            return
        root.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root.parent, prefix=".localframe-migrate-") as temp:
            copy = Path(temp) / DATA_DIR_NAME
            shutil.copytree(legacy, copy)
            if root.exists():
                root.rmdir()  # migration only runs for an empty directory
            os.replace(copy, root)
    except OSError:
        # A failed copy must never block startup; the old data directory remains untouched.
        pass


def _reject_links(path: Path) -> None:
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError(f"拒绝通过链接访问 LocalFrame 存储：{part}")


def data_root() -> Path:
    custom = os.environ.get("LOCALFRAME_DATA_DIR")
    root = Path(custom or DEFAULT_DATA_DIR).expanduser().absolute()
    if not custom and root == default_data_dir():
        _migrate_legacy_default(root)
    try:
        _reject_links(root)
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=root, prefix=".write-test-") as stream:
            stream.write(b"LocalFrame")
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise OSError(f"LocalFrame 数据目录无法写入：{root}；请检查磁盘和权限。") from exc
    return root


def root_key(root: str | Path) -> str:
    path = Path(root).expanduser().resolve()
    normalized = os.path.normcase(str(path)).replace("/", chr(92))
    return hashlib.sha256(normalized.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def root_data_dir(kind: str, root: str | Path) -> Path:
    if kind not in {"catalogs", "faces"}:
        raise ValueError("未知的 LocalFrame 数据类别")
    return data_root() / kind / root_key(root)


def settings_path() -> Path:
    return data_root() / "preferences.ini"


def remove_legacy_root_file(path: str | Path, expected: str) -> bool:
    path = Path(path).absolute()
    try:
        _reject_links(path)
        if not path.is_file() or path.read_text(encoding="utf-8").strip() != str(expected).strip():
            return False
        path.unlink()
        return True
    except (OSError, UnicodeError):
        return False


def check_database_path(path: Path) -> None:
    _reject_links(path)
    for suffix in ("-journal", "-shm", "-wal"):
        side = Path(str(path) + suffix)
        _reject_links(side)
        if side.exists() and not path.exists():
            raise OSError(f"索引主文件缺失，保留日志并停止：{side}")


def _check_schema(db, filename):
    expected = {
        "catalog.sqlite3": {"files": {"path_key", "path", "card_key", "size", "mtime_ns", "seen_at"}},
        "faces.sqlite3": {"photos": {"path", "size", "mtime"}, "people": {"id", "name"},
                          "faces": {"id", "person", "path", "x", "y", "w", "h", "feature"}},
    }
    for table, columns in expected.get(filename, {}).items():
        if not columns.issubset({row[1] for row in db.execute(f"PRAGMA table_info({table})")}):
            raise sqlite3.DatabaseError(f"无法识别旧索引 {filename}：表 {table} 不符合 LocalFrame 格式。")


def migrate_sqlite(source: str | Path, destination: str | Path) -> bool:
    """Publish one consistent snapshot, never unlink the source or replace a competing import."""
    source, destination = Path(source).absolute(), Path(destination).absolute()
    check_database_path(destination)
    if destination.exists():
        return False
    check_database_path(source)
    if not source.is_file():
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".migrating-") as staging:
        copy = Path(staging) / "snapshot"
        uri = source.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=15)) as old, closing(sqlite3.connect(copy)) as new:
            old.backup(new)
            new.execute("PRAGMA journal_mode=DELETE")
            _check_schema(new, destination.name)
            if new.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError(f"旧索引完整性校验未通过：{source}")
        try:
            if os.name == "nt":
                os.rename(copy, destination)  # Windows rename fails if destination exists.
            else:
                os.link(copy, destination)
        except FileExistsError:
            return False
        return True
