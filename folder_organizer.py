"""Move named-person photo groups into folders below a destination directory.

The planner deliberately treats a LocalFrame "photo" as all format files with
the same stem in one directory plus their ``<file>.xmp`` sidecars.  The
destination defaults to the scan root, or may be any folder chosen by the
user; database path remapping keeps indexes usable when the destination stays
inside the scan root and removes the old root entries when photos move outside.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable
from uuid import uuid4

from archive_core import normalized_path, sidecar_path

_INVALID_FOLDER_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_STEMS = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


@dataclass
class FileMove:
    source: str
    destination: str
    sidecar: bool = False
    replace: bool = False
    backup: str | None = None


@dataclass
class CardMove:
    person: str
    folder: str
    old_card_key: str
    new_card_key: str
    primary_source: str
    primary_destination: str
    files: list[FileMove] = field(default_factory=list)
    conflict: bool = False


@dataclass
class SkippedCard:
    label: str
    directory: str
    reason: str
    people: list[str] = field(default_factory=list)


@dataclass
class OrganizePlan:
    root: str
    moves: list[CardMove] = field(default_factory=list)
    skipped: list[SkippedCard] = field(default_factory=list)
    already_in_place: int = 0
    folder_names: dict[str, str] = field(default_factory=dict)
    existing_folders: dict[str, int] = field(default_factory=dict)
    destination_root: str | None = None

    @property
    def card_count(self) -> int:
        return len(self.moves)

    @property
    def file_count(self) -> int:
        return sum(len(item.files) for item in self.moves)

    def to_dict(self) -> dict:
        return asdict(self)


def safe_person_folder_name(name: str) -> str:
    """Return a Windows-safe folder leaf while keeping Chinese names readable."""
    cleaned = _INVALID_FOLDER_CHARS.sub("_", str(name or "").strip())
    cleaned = cleaned.rstrip(" .")
    if not cleaned:
        cleaned = "未命名人物"
    if cleaned.upper().split(".", 1)[0] in _RESERVED_STEMS:
        cleaned = f"_{cleaned}"
    return cleaned


def media_card_key(directory: str | Path, stem: str) -> str:
    # Must match archive_core.scan_media_fast's card grouping key.
    parent_key = normalized_path(directory)
    raw = f"{parent_key}\0{str(stem).casefold()}"
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _same_path(left: Path, right: Path) -> bool:
    return normalized_path(left) == normalized_path(right)


def _destination_is_available(
    destination: Path,
    source: Path,
    reserved: set[str],
    planned_sources: set[str],
) -> bool:
    dest_key = normalized_path(destination)
    if dest_key in reserved:
        return False
    if destination.exists() and dest_key not in planned_sources:
        return False
    # A source/destination pair that is the same file is a no-op, not a conflict.
    if destination.exists() and _same_path(destination, source):
        return True
    return not destination.exists()


def build_plan(
    root: str | Path,
    cards: Iterable,
    names_by_path: dict[str, Iterable[str]],
    *,
    conflict_policy: str = "number",
    destination_root: str | Path | None = None,
) -> OrganizePlan:
    root_path = Path(root).expanduser().resolve()
    destination_path = (
        Path(destination_root).expanduser().resolve()
        if destination_root else root_path
    )
    lookup = {
        normalized_path(path): [str(name).strip() for name in names if str(name).strip()]
        for path, names in (names_by_path or {}).items()
    }
    plan = OrganizePlan(root=str(root_path), destination_root=str(destination_path))
    card_list = list(cards)

    people = {
        name
        for card in card_list
        for entry in card.files
        for name in lookup.get(normalized_path(entry.path), [])
    }
    folder_by_person = {name: safe_person_folder_name(name) for name in sorted(people)}
    leaf_owners: dict[str, set[str]] = {}
    for person, leaf in folder_by_person.items():
        leaf_owners.setdefault(leaf.casefold(), set()).add(person)
    conflicting_leaves = {
        leaf for leaf, owners in leaf_owners.items() if len(owners) > 1
    }
    plan.folder_names = {
        person: leaf
        for person, leaf in folder_by_person.items()
        if leaf.casefold() not in conflicting_leaves
    }

    reserved_destinations: set[str] = set()

    for card in card_list:
        names: list[str] = []
        for entry in card.files:
            for name in lookup.get(normalized_path(entry.path), []):
                if name not in names:
                    names.append(name)

        if not names:
            continue
        label = str(getattr(card, "label", "") or card.files[0].path.stem)
        directory = Path(getattr(card, "directory", card.files[0].path.parent))

        if len(names) > 1:
            plan.skipped.append(SkippedCard(
                label=label,
                directory=str(directory),
                reason="一张照片对应多个命名人物，需先在人物页指定唯一归档人物",
                people=names,
            ))
            continue

        person = names[0]
        leaf = folder_by_person.get(person)
        if not leaf or leaf.casefold() in conflicting_leaves:
            plan.skipped.append(SkippedCard(
                label=label,
                directory=str(directory),
                reason="人物名称清理后与其他人物文件夹重名，请修改名称后再归档",
                people=names,
            ))
            continue

        target_dir = destination_path / leaf
        source_paths = [Path(entry.path) for entry in card.files]
        missing = [path for path in source_paths if not path.is_file()]
        if missing:
            plan.skipped.append(SkippedCard(
                label=label,
                directory=str(directory),
                reason=f"有 {len(missing)} 个源文件不存在，已跳过以免拆散同组格式",
                people=names,
            ))
            continue

        sidecar_paths = [sidecar_path(path) for path in source_paths]
        existing_sidecars = [path for path in sidecar_paths if path.is_file()]
        all_sources = source_paths + existing_sidecars
        source_keys = {normalized_path(path) for path in all_sources}

        counter = 1
        conflict_marked = False
        while True:
            proposed_media: list[tuple[Path, Path]] = []
            proposed_sidecars: list[tuple[Path, Path]] = []
            conflict = False

            for source in source_paths:
                if counter == 1:
                    destination = target_dir / source.name
                else:
                    destination = target_dir / f"{source.stem} ({counter}){source.suffix}"
                if not _destination_is_available(
                    destination, source, reserved_destinations, source_keys
                ):
                    conflict = True
                    break
                proposed_media.append((source, destination))

                source_xmp = sidecar_path(source)
                if source_xmp.is_file():
                    destination_xmp = Path(str(destination) + ".xmp")
                    if not _destination_is_available(
                        destination_xmp, source_xmp, reserved_destinations, source_keys
                    ):
                        conflict = True
                        break
                    proposed_sidecars.append((source_xmp, destination_xmp))

            if not conflict:
                break
            if conflict_policy == "mark":
                proposed_media = [
                    (source, target_dir / source.name) for source in source_paths
                ]
                proposed_sidecars = []
                for source in source_paths:
                    source_xmp = sidecar_path(source)
                    if source_xmp.is_file():
                        proposed_sidecars.append((
                            source_xmp,
                            Path(str(target_dir / source.name) + ".xmp"),
                        ))
                conflict_marked = True
                break
            counter += 1
            if counter > 10000:
                plan.skipped.append(SkippedCard(
                    label=label,
                    directory=str(directory),
                    reason="目标目录存在大量同名文件，已跳过自动编号",
                    people=names,
                ))
                proposed_media = []
                proposed_sidecars = []
                break

        if not proposed_media:
            continue

        physical_pairs = proposed_media + proposed_sidecars
        changed_pairs = [
            (source, destination)
            for source, destination in physical_pairs
            if not _same_path(source, destination)
        ]

        if not changed_pairs:
            plan.already_in_place += 1
            for _source, destination in proposed_media:
                reserved_destinations.add(normalized_path(destination))
            continue

        primary_source, primary_destination = proposed_media[0]
        old_stem = primary_source.stem
        new_stem = primary_destination.stem
        move = CardMove(
            person=person,
            folder=leaf,
            old_card_key=str(getattr(card, "key", "") or media_card_key(directory, old_stem)),
            new_card_key=media_card_key(target_dir, new_stem),
            primary_source=str(primary_source),
            primary_destination=str(primary_destination),
            files=[
                FileMove(
                    source=str(source),
                    destination=str(destination),
                    sidecar=source.suffix.lower() == ".xmp",
                )
                for source, destination in changed_pairs
            ],
            conflict=conflict_marked,
        )
        plan.moves.append(move)
        if target_dir.exists():
            plan.existing_folders[leaf] = plan.existing_folders.get(leaf, 0) + 1
        for item in move.files:
            reserved_destinations.add(normalized_path(item.destination))

    return plan


def unique_folder_name(root: str | Path, leaf: str) -> str:
    root_path = Path(root)
    base = safe_person_folder_name(leaf)
    candidate = base
    counter = 2
    while (root_path / candidate).exists():
        candidate = f"{base} ({counter})"
        counter += 1
    return candidate


def destination_suffix(destination_name: str, old_stem: str) -> str:
    """Return the full suffix chain after a card's common stem.

    Examples: ``a.CR3.xmp`` with old stem ``a`` -> ``.CR3.xmp``.
    """
    name = Path(destination_name).name
    if old_stem and name.lower().startswith(old_stem.lower()):
        suffix = name[len(old_stem):]
        if suffix:
            return suffix
    return Path(destination_name).suffix


def retarget_card_move(move: CardMove, target_dir: str | Path, stem: str | None = None) -> CardMove:
    target = Path(target_dir)
    old_primary = Path(move.primary_destination)
    new_stem = stem or old_primary.stem
    old_stem = old_primary.stem
    for item in move.files:
        suffix = destination_suffix(Path(item.destination).name, old_stem)
        item.destination = str(target / f"{new_stem}{suffix}")
        item.replace = False
        item.backup = None
    primary_suffix = Path(move.primary_source).suffix
    move.primary_destination = str(target / f"{new_stem}{primary_suffix}")
    move.folder = target.name
    move.new_card_key = media_card_key(target, new_stem)
    move.conflict = False
    return move


def available_common_stem(
    target_dir: str | Path,
    move: CardMove,
    *,
    reserved: set[str] | None = None,
    start: int = 2,
) -> str:
    target = Path(target_dir)
    old_stem = Path(move.primary_destination).stem
    suffixes = [
        destination_suffix(Path(item.destination).name, old_stem)
        for item in move.files
    ]
    used = reserved or set()
    counter = max(2, start)
    while True:
        stem = f"{old_stem} ({counter})" if counter > 1 else old_stem
        blocked = False
        for suffix in suffixes:
            candidate = target / f"{stem}{suffix}"
            if candidate.exists() or normalized_path(candidate) in used:
                blocked = True
                break
        if not blocked:
            return stem
        counter += 1
        if counter > 10000:
            raise RuntimeError("目标目录存在大量同名文件")


def _relative_face_key(root: Path, path: str | Path) -> str:
    resolved_root = root.resolve(strict=False)
    resolved_path = Path(path).expanduser().resolve(strict=False)
    relative = resolved_path.relative_to(resolved_root)
    return Path(os.path.normcase(str(relative))).as_posix()


def remap_face_database(
    db_path: str | Path | None,
    root: str | Path,
    mappings: list[tuple[str, str]],
    *,
    replace_keys: set[str] | None = None,
) -> None:
    if db_path is None or not mappings:
        return
    path = Path(db_path)
    if not path.is_file():
        return
    root_path = Path(root)
    connection = sqlite3.connect(str(path), timeout=15)
    try:
        # faces.path references photos.path without ON UPDATE CASCADE; this
        # migration updates both keys together, so defer enforcement for the
        # short transaction instead of deleting and recreating face rows.
        connection.execute("PRAGMA foreign_keys=OFF")
        for old_path, new_path in mappings:
            old_key = _relative_face_key(root_path, old_path)
            try:
                new_key = _relative_face_key(root_path, new_path)
            except ValueError:
                # Moved outside the active scan root: this root's library no
                # longer owns the photo, so drop its local index entries.
                connection.execute("DELETE FROM faces WHERE path=?", (old_key,))
                connection.execute("DELETE FROM photos WHERE path=?", (old_key,))
                connection.execute(
                    "DELETE FROM photo_overrides WHERE path=?", (old_key,)
                )
                continue
            if old_key == new_key:
                continue
            # Replacing an existing destination removes that old photo's face
            # index; otherwise its faces would share the path with the moved file.
            if replace_keys and new_key in replace_keys:
                connection.execute("DELETE FROM faces WHERE path=?", (new_key,))
            # A stale row for a currently absent destination must not block the
            # primary-key update. Its face records also belong to the old file.
            connection.execute("DELETE FROM photos WHERE path=?", (new_key,))
            connection.execute("UPDATE photos SET path=? WHERE path=?", (new_key, old_key))
            connection.execute("UPDATE faces SET path=? WHERE path=?", (new_key, old_key))
        connection.commit()
    finally:
        connection.close()


def remap_catalog_database(
    db_path: str | Path | None,
    mappings: list[tuple[str, str, str, str]],
    *,
    root: str | Path | None = None,
) -> None:
    """mappings contain (old_path, new_path, old_card_key, new_card_key)."""
    if db_path is None or not mappings:
        return
    path = Path(db_path)
    if not path.is_file():
        return
    root_path = Path(root).expanduser().resolve() if root is not None else None
    connection = sqlite3.connect(str(path), timeout=15)
    try:
        card_keys: set[tuple[str, str]] = set()
        removed_card_keys: set[str] = set()
        for old_path, new_path, old_card_key, new_card_key in mappings:
            old_key = normalized_path(old_path)
            new_key = normalized_path(new_path)
            if old_key == new_key:
                continue
            outside_root = False
            if root_path is not None:
                try:
                    Path(new_path).expanduser().resolve(strict=False).relative_to(root_path)
                except ValueError:
                    outside_root = True
            if outside_root:
                connection.execute("DELETE FROM file_marks WHERE path_key=?", (old_key,))
                connection.execute("DELETE FROM files WHERE path_key=?", (old_key,))
                if old_card_key:
                    removed_card_keys.add(str(old_card_key))
                continue
            connection.execute("DELETE FROM file_marks WHERE path_key=?", (new_key,))
            connection.execute("DELETE FROM files WHERE path_key=?", (new_key,))
            connection.execute(
                "UPDATE files SET path_key=?, path=?, card_key=? WHERE path_key=?",
                (new_key, str(new_path), new_card_key, old_key),
            )
            connection.execute(
                "UPDATE file_marks SET path_key=?, card_key=? WHERE path_key=?",
                (new_key, new_card_key, old_key),
            )
            if old_card_key and new_card_key:
                card_keys.add((str(old_card_key), str(new_card_key)))

        # A card has several format files; remap its group mark only once after
        # all file rows have moved, otherwise the second format would delete
        # the card row migrated by the first.
        for old_card_key, new_card_key in card_keys:
            if old_card_key == new_card_key:
                continue
            connection.execute("DELETE FROM card_marks WHERE card_key=?", (new_card_key,))
            connection.execute(
                "UPDATE card_marks SET card_key=? WHERE card_key=?",
                (new_card_key, old_card_key),
            )
        for old_card_key in removed_card_keys:
            remaining = connection.execute(
                "SELECT 1 FROM files WHERE card_key=? LIMIT 1", (old_card_key,)
            ).fetchone()
            if not remaining:
                connection.execute(
                    "DELETE FROM card_marks WHERE card_key=?", (old_card_key,)
                )
        connection.commit()
    finally:
        connection.close()


def apply_plan(
    plan: OrganizePlan | dict,
    *,
    face_db_path: str | Path | None = None,
    catalog_db_path: str | Path | None = None,
    backup_dir: str | Path | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    if isinstance(plan, dict):
        plan = OrganizePlan(
            root=plan["root"],
            moves=[CardMove(**{**item, "files": [FileMove(**f) for f in item["files"]]}) for item in plan.get("moves", [])],
            skipped=[SkippedCard(**item) for item in plan.get("skipped", [])],
            already_in_place=plan.get("already_in_place", 0),
            folder_names=plan.get("folder_names", {}),
            existing_folders=plan.get("existing_folders", {}),
            destination_root=plan.get("destination_root"),
        )

    root = Path(plan.root)
    backup_root = Path(backup_dir) if backup_dir else None
    moved_cards: list[dict] = []
    failures: list[dict] = []
    replaced_files: list[dict] = []
    total = len(plan.moves)

    for index, card_move in enumerate(plan.moves, 1):
        # (new destination, original source, backed-up destination path)
        completed: list[tuple[Path, Path, Path | None]] = []
        try:
            for file_move in card_move.files:
                source = Path(file_move.source)
                destination = Path(file_move.destination)
                if _same_path(source, destination):
                    continue
                if not source.is_file():
                    raise FileNotFoundError(str(source))
                backup_path: Path | None = None
                if destination.exists():
                    if not file_move.replace:
                        raise FileExistsError(str(destination))
                    if backup_root is None:
                        raise ValueError("替换同名文件前必须设置备份目录")
                    backup_root.mkdir(parents=True, exist_ok=True)
                    backup_path = backup_root / f"{uuid4().hex[:10]}_{destination.name}"
                    counter = 2
                    while backup_path.exists():
                        backup_path = backup_root / f"{uuid4().hex[:10]}_{destination.name}"
                        counter += 1
                    shutil.move(str(destination), str(backup_path))
                    file_move.backup = str(backup_path)
                    replaced_files.append({
                        "destination": str(destination),
                        "backup": str(backup_path),
                    })
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(destination))
                completed.append((destination, source, backup_path))

            path_mappings = [(item.source, item.destination) for item in card_move.files]
            replace_keys = {
                normalized_path(item.destination)
                for item in card_move.files if item.replace
            }
            remap_face_database(
                face_db_path, root, path_mappings, replace_keys=replace_keys
            )
            remap_catalog_database(
                catalog_db_path,
                [
                    (old, new, card_move.old_card_key, card_move.new_card_key)
                    for old, new in path_mappings
                ],
                root=root,
            )
            moved_cards.append({
                "person": card_move.person,
                "folder": card_move.folder,
                "old_card_key": card_move.old_card_key,
                "new_card_key": card_move.new_card_key,
                "primary_destination": card_move.primary_destination,
                "file_count": len(card_move.files),
            })
        except Exception as exc:
            # Roll this card's physical moves back and restore replaced files;
            # database transactions are per card, so a DB failure does not leave
            # a partial path rename.
            for moved_destination, original_source, backup_path in reversed(completed):
                try:
                    if moved_destination.exists():
                        original_source.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(moved_destination), str(original_source))
                except OSError:
                    pass
                try:
                    if backup_path is not None and backup_path.exists() and not moved_destination.exists():
                        shutil.move(str(backup_path), str(moved_destination))
                except OSError:
                    pass
            failures.append({
                "label": Path(card_move.primary_source).stem,
                "person": card_move.person,
                "error": str(exc),
            })
        if progress:
            progress(index, total)

    return {
        "root": str(root),
        "moved_cards": moved_cards,
        "moved_files": sum(item["file_count"] for item in moved_cards),
        "replaced_files": replaced_files,
        "backup_dir": str(backup_root) if backup_root else None,
        "skipped": [asdict(item) for item in plan.skipped],
        "already_in_place": plan.already_in_place,
        "failures": failures,
    }
