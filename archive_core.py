"""Offline media catalog and metadata persistence for LocalFrame."""
from __future__ import annotations

import hashlib
from app_storage import check_database_path, migrate_sqlite, root_data_dir, root_key
from concurrent.futures import Future, ThreadPoolExecutor
import json
import os
import sqlite3
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

from windows_rating import WindowsRatingUnsupported, supports_windows_rating, write_windows_rating

APP_DIR_NAME = ".localframe"
_CATALOG_CLOSE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="catalog-close")
XMP_NS = "http://ns.adobe.com/xap/1.0/"
RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
X_NS = "adobe:ns:meta/"
LOCAL_NS = "https://localframe.app/ns/1.0/"
ET.register_namespace("x", X_NS)
ET.register_namespace("rdf", RDF_NS)
ET.register_namespace("xmp", XMP_NS)
ET.register_namespace("lf", LOCAL_NS)

# Includes common raster, layered, and camera-raw formats. Preview support is
# independent: RAW/PSD files remain visible even if no local decoder is present.
MEDIA_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff",
    ".webp", ".avif", ".heic", ".heif", ".jxl", ".psd", ".psb",
    ".raw", ".cr2", ".cr3", ".nef", ".nrw", ".arw", ".srf",
    ".sr2", ".dng", ".raf", ".orf", ".rw2", ".pef", ".ptx",
    ".3fr", ".fff", ".iiq", ".k25", ".kdc", ".mos", ".mrw",
    ".rwl", ".x3f", ".erf", ".mef", ".cap", ".eip",
}
PREVIEW_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif", ".avif", ".heic", ".heif"}


def normalized_path(path: Path | str) -> str:
    """Case-insensitive path key while retaining a stable local identity."""
    value = os.path.normpath(os.path.abspath(os.fspath(path)))
    return value.replace("/", "\\").casefold()


def is_network_path(path: str | Path) -> bool:
    value = os.fspath(path)
    if value.startswith("\\\\") or value.startswith("//"):
        return True
    if os.name == "nt" and len(value) >= 2 and value[1] == ":":
        try:
            import ctypes
            drive_root = value[:2] + "\\"
            return ctypes.windll.kernel32.GetDriveTypeW(drive_root) == 4
        except (AttributeError, OSError):
            return False
    return False

def fingerprint_file(path: Path, size: int) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            digest.update(stream.read(65536))
            if size > 65536:
                stream.seek(max(0, size - 65536))
                digest.update(stream.read(65536))
    except OSError:
        return "unavailable"
    digest.update(str(size).encode("ascii"))
    return digest.hexdigest()[:20]


@dataclass(frozen=True)
class FileEntry:
    path: Path
    size: int
    mtime_ns: int
    capture_time: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    decode_error: Optional[str] = None
    fingerprint: str = ""

    @property
    def extension(self) -> str:
        return self.path.suffix.upper().lstrip(".") or "无扩展名"

    @property
    def timestamp(self) -> float:
        return self.capture_time if self.capture_time is not None else self.mtime_ns / 1_000_000_000

    @property
    def date_source(self) -> str:
        return "拍摄时间" if self.capture_time is not None else "文件修改时间"


@dataclass(frozen=True)
class MediaCard:
    key: str
    label: str
    directory: Path
    files: tuple[FileEntry, ...]
    sort_timestamp: Optional[float]

    @property
    def preview_file(self) -> Optional[FileEntry]:
        preferred = sorted(self.files, key=lambda f: (f.path.suffix.casefold() not in PREVIEW_EXTENSIONS, f.path.name.casefold()))
        return next((f for f in preferred if f.path.suffix.casefold() in PREVIEW_EXTENSIONS), None)


@dataclass(frozen=True)
class MarkState:
    rating: int = 0
    flag: str = ""
    person: str = ""


@dataclass
class ScanResult:
    cards: list[MediaCard] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files_seen: int = 0


def _read_exif(path: Path) -> tuple[Optional[float], Optional[int], Optional[int], Optional[str]]:
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None, None, None, "未安装 Pillow，无法读取尺寸及 EXIF"
    try:
        with Image.open(path) as image:
            width, height = image.size
            exif = image.getexif()
            nested = {}
            try:
                nested = exif.get_ifd(0x8769)
            except Exception:
                pass
            raw = nested.get(36867) or exif.get(36867) or nested.get(36868) or exif.get(36868) or exif.get(306)
            offset = nested.get(36881) or exif.get(36881)
            capture: Optional[float] = None
            if raw:
                text = str(raw).strip().replace("/", ":", 2)
                try:
                    parsed = datetime.strptime(text[:19], "%Y:%m:%d %H:%M:%S")
                    if offset:
                        sign = -1 if str(offset).startswith("-") else 1
                        hh, mm = str(offset).lstrip("+-").split(":")[:2]
                        from datetime import timedelta
                        parsed = parsed.replace(tzinfo=timezone(sign * timedelta(hours=int(hh), minutes=int(mm))))
                    capture = parsed.timestamp()
                except (ValueError, TypeError, OverflowError):
                    capture = None
            return capture, width, height, None
    except Exception as exc:
        return None, None, None, f"无法读取图像信息：{exc}"


def scan_media(root: str | Path, cancel: Optional[threading.Event] = None, progress: Optional[Callable[[int, str], None]] = None) -> ScanResult:
    """Recursively enumerate local image-like files without moving or changing them."""
    if is_network_path(root):
        raise ValueError("只允许扫描本机磁盘上的文件夹，不支持网络共享路径。")
    root_path = Path(root).expanduser().resolve()
    if not root_path.is_dir():
        raise ValueError("请选择一个存在的本地文件夹。")
    if is_network_path(root_path):
        raise ValueError("只允许扫描本机磁盘上的文件夹，不支持网络共享路径。")
    result = ScanResult()
    groups: dict[tuple[str, str], list[FileEntry]] = {}
    def walk_error(exc: OSError) -> None:
        result.warnings.append(f"无法访问文件夹 {getattr(exc, 'filename', '') or ''}: {exc}")

    for current, dirs, names in os.walk(root_path, topdown=True, followlinks=False, onerror=walk_error):
        if cancel and cancel.is_set():
            break
        current_path = Path(current)
        dirs[:] = sorted([d for d in dirs if d != APP_DIR_NAME and not (current_path / d).is_symlink()], key=str.casefold)
        for name in sorted(names, key=str.casefold):
            if cancel and cancel.is_set():
                break
            path = current_path / name
            if path.suffix.casefold() not in MEDIA_EXTENSIONS or path.is_symlink():
                continue
            try:
                stat = path.stat()
            except OSError as exc:
                result.warnings.append(f"无法访问 {path}: {exc}")
                continue
            if cancel and cancel.is_set():
                break
            capture, width, height, decode_error = _read_exif(path)
            if width and height and ((width * height > 120_000_000) or max(width, height) > 25_000):
                decode_error = "图像尺寸非常大；读取预览时会缩小显示"
            entry = FileEntry(path=path, size=stat.st_size, mtime_ns=stat.st_mtime_ns, capture_time=capture, width=width, height=height, decode_error=decode_error, fingerprint=fingerprint_file(path,stat.st_size))
            group_key = (normalized_path(current_path), path.stem.casefold())
            groups.setdefault(group_key, []).append(entry)
            result.files_seen += 1
            if progress and result.files_seen % 25 == 0:
                progress(result.files_seen, str(path))
    for (parent_key, stem), files in groups.items():
        files.sort(key=lambda f: (f.path.suffix.casefold(), f.path.name.casefold()))
        # Sort by best available capture time, then filesystem timestamp for files missing EXIF.
        timestamp = min((f.capture_time if f.capture_time is not None else f.mtime_ns / 1e9 for f in files), default=None)
        key = hashlib.sha256(f"{parent_key}\0{stem}".encode("utf-8", "surrogatepass")).hexdigest()[:24]
        result.cards.append(MediaCard(key, files[0].path.stem, files[0].path.parent, tuple(files), timestamp))
    result.cards.sort(key=lambda card: (card.sort_timestamp is None, card.sort_timestamp or 0, normalized_path(card.directory), card.label.casefold()))
    if progress:
        progress(result.files_seen, "扫描完成")
    return result


def scan_media_fast(root: str | Path, cancel: Optional[threading.Event] = None, progress: Optional[Callable[[int, str], None]] = None) -> ScanResult:
    """Fast filename/stat-only scan; EXIF is read lazily during preview/details."""
    root_path = Path(root).expanduser().resolve()
    if not root_path.is_dir():
        raise ValueError("请选择一个存在的本地文件夹。")
    if is_network_path(root_path):
        raise ValueError("只允许扫描本机磁盘上的文件夹，不支持网络共享路径。")
    result = ScanResult()
    groups: dict[tuple[str, str], list[FileEntry]] = {}
    def walk_error(exc: OSError) -> None:
        result.warnings.append(f"无法访问文件夹 {getattr(exc, 'filename', '') or ''}: {exc}")
    for current, dirs, names in os.walk(root_path, topdown=True, followlinks=False, onerror=walk_error):
        if cancel and cancel.is_set(): break
        current_path = Path(current)
        dirs[:] = sorted([d for d in dirs if d != APP_DIR_NAME and not (current_path / d).is_symlink()], key=str.casefold)
        for name in sorted(names, key=str.casefold):
            if cancel and cancel.is_set(): break
            path = current_path / name
            if path.suffix.casefold() not in MEDIA_EXTENSIONS or path.is_symlink(): continue
            try: stat=path.stat()
            except OSError as exc:
                result.warnings.append(f"无法访问 {path}: {exc}"); continue
            entry=FileEntry(path=path,size=stat.st_size,mtime_ns=stat.st_mtime_ns,fingerprint=fingerprint_file(path,stat.st_size))
            groups.setdefault((normalized_path(current_path),path.stem.casefold()),[]).append(entry)
            result.files_seen+=1
            if progress and result.files_seen%50==0: progress(result.files_seen,str(path))
    for (parent_key,stem),files in groups.items():
        files.sort(key=lambda f:(f.path.suffix.casefold(),f.path.name.casefold()))
        timestamp=min((f.mtime_ns/1e9 for f in files),default=None)
        key=hashlib.sha256(f"{parent_key}\0{stem}".encode("utf-8","surrogatepass")).hexdigest()[:24]
        result.cards.append(MediaCard(key,files[0].path.stem,files[0].path.parent,tuple(files),timestamp))
    result.cards.sort(key=lambda card:(card.sort_timestamp is None,card.sort_timestamp or 0,normalized_path(card.directory),card.label.casefold()))
    if progress: progress(result.files_seen,"扫描完成")
    return result


def decode_pixels(path: str | Path, max_size=(1600, 1200), fast=False):
    """Return oriented display pixels; no intermediate lossy codec."""
    import io
    from PIL import Image, ImageOps, ImageCms
    with Image.open(path) as source:
        rotated = source.getexif().get(274, 1) in (5, 6, 7, 8)
        bounds = max_size[::-1] if rotated else max_size
        scale = min(1, bounds[0] / source.width, bounds[1] / source.height)
        source.draft(source.mode, (max(1, round(source.width * scale)), max(1, round(source.height * scale))))
        image = source
        if "transparency" in source.info or source.mode in ("P", "LA", "PA"):
            image = source.convert("RGBA")
        image.thumbnail(max_size[::-1] if rotated else max_size,
                        Image.Resampling.BILINEAR if fast else Image.Resampling.LANCZOS)
        image = ImageOps.exif_transpose(image)
        icc = source.info.get("icc_profile")
        if icc:
            alpha = image.getchannel("A") if "A" in image.getbands() and image.mode != "LAB" else None
            try:
                profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                color = image.convert("RGB") if image.mode == "RGBA" else image
                image = ImageCms.profileToProfile(color, profile, ImageCms.createProfile("sRGB"), outputMode="RGB")
                if alpha is not None: image.putalpha(alpha)
            except (ImageCms.PyCMSError, OSError, ValueError):
                pass
        return image.convert("RGBA")


def decode_image(path: str | Path, max_size=(1600, 1200), fast=False) -> bytes:
    """Compatibility interface for callers expecting lossless PNG bytes."""
    import io
    output = io.BytesIO()
    image = decode_pixels(path, max_size, fast)
    image.info.clear()  # pixels are already display-referred
    image.save(output, "PNG", compress_level=1)
    return output.getvalue()


def sidecar_path(image_path: str | Path) -> Path:
    return Path(str(image_path) + ".xmp")


def read_xmp(path: str | Path) -> Optional[MarkState]:
    sidecar = sidecar_path(path)
    if not sidecar.is_file():
        return None
    try:
        root = ET.parse(sidecar).getroot()
        descriptions = root.findall(f".//{{{RDF_NS}}}Description")
        if not descriptions:
            return None
        node = descriptions[0]
        rating = node.get(f"{{{XMP_NS}}}Rating", "0")
        flag = node.get(f"{{{LOCAL_NS}}}flag", "")
        person = node.get(f"{{{LOCAL_NS}}}person", "")
        return MarkState(max(0, min(5, int(rating))), flag if flag in ("", "keep", "reject") else "", person)
    except (ET.ParseError, OSError, ValueError):
        return None


def write_xmp(path: str | Path, state: MarkState) -> None:
    sidecar = sidecar_path(path)
    if sidecar.exists():
        try:
            root = ET.parse(sidecar).getroot()
        except (ET.ParseError, OSError):
            root = ET.Element(f"{{{X_NS}}}xmpmeta")
    else:
        root = ET.Element(f"{{{X_NS}}}xmpmeta")
    rdf = root.find(f".//{{{RDF_NS}}}RDF")
    if rdf is None:
        rdf = ET.SubElement(root, f"{{{RDF_NS}}}RDF")
    description = rdf.find(f"{{{RDF_NS}}}Description")
    if description is None:
        description = ET.SubElement(rdf, f"{{{RDF_NS}}}Description", {f"{{{RDF_NS}}}about": ""})
    description.set(f"{{{XMP_NS}}}Rating", str(state.rating))
    description.set(f"{{{LOCAL_NS}}}flag", state.flag)
    description.set(f"{{{LOCAL_NS}}}person", state.person)
    payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=sidecar.name + ".", suffix=".tmp", dir=str(sidecar.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, sidecar)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


class Catalog:
    """SQLite catalog; ratings also sync to Windows System.Rating."""
    def __init__(self, root: str | Path):
        if is_network_path(root):
            raise ValueError("只允许本地磁盘目录。")
        self.root = Path(root).expanduser().resolve()
        if is_network_path(self.root):
            raise ValueError("只允许本地磁盘目录。")
        self.directory = root_data_dir("catalogs", self.root)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.portable = False
        self.startup_warnings: list[str] = []
        self.path = self.directory / "catalog.sqlite3"
        old_key = hashlib.sha256(normalized_path(self.root).encode("utf-8", "surrogatepass")).hexdigest()[:24]
        new_legacy_key = root_key(self.root)
        legacy_paths = (
            self.root / APP_DIR_NAME / "catalog.sqlite3",
            Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LocalFrame" / "catalogs" / old_key / "catalog.sqlite3",
            Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LocalFrame" / "data" / "catalogs" / new_legacy_key / "catalog.sqlite3",
        )
        check_database_path(self.path)
        if not self.path.exists():
            for legacy in legacy_paths:
                if migrate_sqlite(legacy, self.path):
                    self.startup_warnings.append(f"已导入旧索引快照，原库保留：{legacy}")
                    break
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), timeout=15, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if str(self.path) != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS card_marks (
                card_key TEXT PRIMARY KEY, rating INTEGER NOT NULL DEFAULT 0 CHECK(rating BETWEEN 0 AND 5),
                flag TEXT NOT NULL DEFAULT '', person TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS file_marks (
                path_key TEXT PRIMARY KEY, card_key TEXT NOT NULL, rating INTEGER, flag TEXT, person TEXT, updated_at TEXT NOT NULL,
                CHECK(rating IS NULL OR rating BETWEEN 0 AND 5), CHECK(flag IS NULL OR flag IN ('', 'keep', 'reject'))
            );
            CREATE TABLE IF NOT EXISTS files (
                path_key TEXT PRIMARY KEY, path TEXT NOT NULL, card_key TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, fingerprint TEXT NOT NULL DEFAULT '', seen_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_files_card ON files(card_key);
        """)
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(files)").fetchall()}
        if "fingerprint" not in columns:
            self.db.execute("ALTER TABLE files ADD COLUMN fingerprint TEXT NOT NULL DEFAULT ''")
        self.db.commit()

    def close(self) -> None:
        with self._lock:
            if self.db:
                db, self.db = self.db, None
                try:
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                finally:
                    db.close()

    def close_async(self) -> Future:
        """Close/checkpoint off-thread; suitable for GUI callers. Repeated calls are safe."""
        return _CATALOG_CLOSE_EXECUTOR.submit(self.close)

    def __enter__(self) -> "Catalog":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def get_state(self, card: MediaCard, file_path: Optional[Path] = None) -> MarkState:
        with self._lock:
            group = self.db.execute("SELECT rating,flag,person FROM card_marks WHERE card_key=?", (card.key,)).fetchone()
            base = MarkState(group["rating"], group["flag"], group["person"]) if group else MarkState()
            if file_path is None:
                return base
            file = self.db.execute("SELECT rating,flag,person FROM file_marks WHERE path_key=?", (normalized_path(file_path),)).fetchone()
            if not file:
                return base
            return MarkState(base.rating if file["rating"] is None else file["rating"], base.flag if file["flag"] is None else file["flag"], base.person if file["person"] is None else file["person"])

    def has_file_override(self, path: Path, field_name: str) -> bool:
        with self._lock:
            row = self.db.execute(f"SELECT {field_name} FROM file_marks WHERE path_key=?", (normalized_path(path),)).fetchone()
            return bool(row and row[field_name] is not None)

    def set_field(self, card: MediaCard, field_name: str, value: int | str, file_path: Optional[Path] = None) -> list[str]:
        return self._set_field(card, field_name, value, file_path, group=False)

    def _set_field(self, card, field_name, value, file_path, group):
        if field_name not in {"rating", "flag", "person"}:
            raise ValueError("不支持的标记字段")
        if field_name == "rating" and (not isinstance(value, int) or not 0 <= value <= 5):
            raise ValueError("星级必须为 0–5")
        if field_name == "flag" and value not in ("", "keep", "reject"):
            raise ValueError("旗标值无效")
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._lock, self.db:
            if file_path is None:
                current = self.get_state(card)
                updated = MarkState(value if field_name == "rating" else current.rating, value if field_name == "flag" else current.flag, value if field_name == "person" else current.person)
                self.db.execute("INSERT INTO card_marks(card_key,rating,flag,person,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(card_key) DO UPDATE SET rating=excluded.rating,flag=excluded.flag,person=excluded.person,updated_at=excluded.updated_at", (card.key, updated.rating, updated.flag, updated.person, now))
            else:
                path_key = normalized_path(file_path)
                current = self.get_state(card, file_path)
                col_rating = value if field_name == "rating" else (current.rating if self.has_file_override(file_path, "rating") else None)
                col_flag = value if field_name == "flag" else (current.flag if self.has_file_override(file_path, "flag") else None)
                col_person = value if field_name == "person" else (current.person if self.has_file_override(file_path, "person") else None)
                self.db.execute("INSERT INTO file_marks(path_key,card_key,rating,flag,person,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(path_key) DO UPDATE SET card_key=excluded.card_key,rating=COALESCE(excluded.rating,file_marks.rating),flag=COALESCE(excluded.flag,file_marks.flag),person=COALESCE(excluded.person,file_marks.person),updated_at=excluded.updated_at", (path_key, card.key, col_rating, col_flag, col_person, now))
            if group:
                for entry in card.files:
                    key = normalized_path(entry.path)
                    self.db.execute(f"UPDATE file_marks SET {field_name}=NULL WHERE path_key=?", (key,))
                    self.db.execute("DELETE FROM file_marks WHERE path_key=? AND rating IS NULL AND flag IS NULL AND person IS NULL", (key,))
            self.db.commit()
            warnings: list[str] = []
            if field_name == "rating":
                targets = [entry.path for entry in card.files] if file_path is None else [Path(file_path)]
                warnings.extend(self._sync_windows_ratings(card, targets))
            warnings.extend(self._sync_sidecars(card))
            return warnings

    def clear_file_override(self, card: MediaCard, field_name: str, path: Path) -> list[str]:
        if field_name not in {"rating", "flag", "person"}:
            raise ValueError("不支持的标记字段")
        with self._lock:
            self.db.execute(f"UPDATE file_marks SET {field_name}=NULL WHERE path_key=?", (normalized_path(path),))
            self.db.execute("DELETE FROM file_marks WHERE path_key=? AND rating IS NULL AND flag IS NULL AND person IS NULL", (normalized_path(path),))
            self.db.commit()
            warnings: list[str] = []
            if field_name == "rating":
                warnings.extend(self._sync_windows_ratings(card, [path]))
            warnings.extend(self._sync_sidecars(card))
            return warnings

    def apply_to_card(self, card: MediaCard, field_name: str, value: int | str) -> list[str]:
        return self._set_field(card, field_name, value, None, group=True)

    def apply_person_to_directory(self, cards: Iterable[MediaCard], directory: Path, person: str) -> tuple[int, list[str]]:
        count = 0
        warnings: list[str] = []
        target = normalized_path(directory)
        person = person.strip()
        for card in cards:
            if normalized_path(card.directory) != target:
                continue
            try:
                notes = self.apply_to_card(card, "person", person)
            except Exception as exc:
                notes = [f"{card.label}：标记写入失败：{exc}"]
            else:
                count += 1
            warnings.extend(notes[:max(0, 4 - len(warnings))])
        return count, warnings

    def reconcile(self, card: MediaCard) -> list[str]:
        """Import sidecars for new records; DB wins if a known record conflicts."""
        warnings: list[str] = []
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._lock:
            has_card = self.db.execute("SELECT 1 FROM card_marks WHERE card_key=?", (card.key,)).fetchone() is not None
            for item in card.files:
                key = normalized_path(item.path)
                old_file = self.db.execute("SELECT size,mtime_ns,fingerprint FROM files WHERE path_key=?", (key,)).fetchone()
                if old_file and old_file["fingerprint"] and item.fingerprint and old_file["fingerprint"] != item.fingerprint:
                    warnings.append(f"相同路径下的文件内容可能已替换；仍按路径保留原标注，请人工复核：{item.path.name}")
                elif old_file and (old_file["size"] != item.size or old_file["mtime_ns"] != item.mtime_ns):
                    warnings.append(f"文件大小或修改时间已变化；仍按路径保留标注，请人工复核：{item.path.name}")
                file_row = self.db.execute("SELECT rating,flag,person FROM file_marks WHERE path_key=?", (key,)).fetchone()
                sidecar = read_xmp(item.path)
                if sidecar and not has_card and not file_row:
                    self.db.execute("INSERT INTO file_marks(path_key,card_key,rating,flag,person,updated_at) VALUES(?,?,?,?,?,?)", (key, card.key, sidecar.rating, sidecar.flag, sidecar.person, now))
                elif sidecar and (has_card or file_row):
                    effective = self.get_state(card, item.path)
                    if sidecar.flag != effective.flag or sidecar.person != effective.person:
                        warnings.append(f"SQLite 与 XMP 的旗标/人物标记不一致，已采用 SQLite：{item.path.name}")
                self.db.execute("INSERT INTO files(path_key,path,card_key,size,mtime_ns,fingerprint,seen_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(path_key) DO UPDATE SET path=excluded.path,card_key=excluded.card_key,size=excluded.size,mtime_ns=excluded.mtime_ns,fingerprint=excluded.fingerprint,seen_at=excluded.seen_at", (key, str(item.path), card.key, item.size, item.mtime_ns, item.fingerprint, now))
            self.db.commit()
            warnings.extend(self._sync_sidecars(card))
        return warnings

    def _sync_windows_ratings(self, card: MediaCard, paths: Iterable[Path]) -> list[str]:
        warnings: list[str] = []
        updates: list[tuple[int, int, str, str, str]] = []
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        for raw_path in paths:
            path = Path(raw_path)
            if not supports_windows_rating(path):
                continue
            state = self.get_state(card, path)
            try:
                changed = write_windows_rating(path, state.rating)
            except WindowsRatingUnsupported:
                continue
            except (OSError, ValueError) as exc:
                warnings.append(f"系统星级写入失败 {path.name}: {exc}")
                continue
            if not changed:
                continue
            try:
                stat = path.stat()
                updates.append((
                    stat.st_size,
                    stat.st_mtime_ns,
                    fingerprint_file(path, stat.st_size),
                    now,
                    normalized_path(path),
                ))
            except OSError as exc:
                warnings.append(f"系统星级已写入，但无法更新索引 {path.name}: {exc}")
        if updates:
            try:
                self.db.executemany(
                    "UPDATE files SET size=?,mtime_ns=?,fingerprint=?,seen_at=? WHERE path_key=?",
                    updates,
                )
                self.db.commit()
            except sqlite3.Error as exc:
                warnings.append(f"系统星级写入后刷新索引失败：{exc}")
        return warnings

    def _sync_sidecars(self, card: MediaCard) -> list[str]:
        warnings: list[str] = []
        for item in card.files:
            try:
                state = self.get_state(card, item.path)
                sidecar = read_xmp(item.path)
                has_sidecar_flags = bool(sidecar and (sidecar.flag or sidecar.person))
                if state.flag or state.person or has_sidecar_flags:
                    write_xmp(item.path, state)
            except (OSError, PermissionError) as exc:
                warnings.append(f"边车写入失败 {item.path.name}: {exc}")
        return warnings


def format_bytes(value: int) -> str:
    units = ("B", "KB", "MB", "GB", "TB")
    amount = float(value)
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{value} B"


def format_timestamp(value: Optional[float]) -> str:
    if value is None:
        return "时间未知"
    try:
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, OverflowError):
        return "时间未知"

def format_image_info(entry: FileEntry) -> str:
    dimensions = f"{entry.width} × {entry.height} px" if entry.width and entry.height else "尺寸不可用"
    return f"{entry.path}\n{format_bytes(entry.size)} · {dimensions} · {entry.date_source} {format_timestamp(entry.timestamp)}"
