"""Tree state, local records and filesystem boundary for FolderSelector."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from archive_core import normalized_path
from folder_selector_models import (
    FolderAction,
    FolderActionId,
    FolderNode,
    FolderSelectorSnapshot,
    InlineEditState,
)


INVALID_NAMES = {".", ".."}
WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class QtFileSystemGateway:
    """Real local side effects. No delete API is intentionally exposed."""

    def path_exists(self, path: str) -> bool:
        return Path(path).exists()

    def can_access(self, path: str) -> bool:
        try:
            return os.access(path, os.R_OK | os.X_OK)
        except OSError:
            return False

    def create_folder(self, parent_path: str, name: str) -> str:
        target = Path(parent_path) / name
        target.mkdir(parents=False, exist_ok=False)
        return normalized_path(target)

    def rename_folder(self, path: str, new_name: str) -> str:
        source = Path(path)
        target = source.with_name(new_name)
        source.rename(target)
        return normalized_path(target)

    def reveal(self, path: str) -> None:
        target = Path(path)
        if sys.platform == "win32":
            # explorer returns a non-zero exit code even on success; do not check it.
            if target.is_file():
                os.startfile(f'explorer.exe /select,"{target}"')  # type: ignore[attr-defined]
            else:
                os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            os.system(f'open "{target}"')
        else:
            os.system(f'xdg-open "{target}"')

    def copy_text(self, text: str) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)


def validate_folder_name(name: str, sibling_names: list[str], original: str = "") -> str:
    """Return an error message, or an empty string when valid."""
    cleaned = (name or "").strip()
    if not cleaned:
        return "文件夹名称不能为空"
    if cleaned in INVALID_NAMES:
        return "不能使用 . 或 .. 作为名称"
    if any(ord(ch) < 32 for ch in cleaned):
        return "名称不能包含控制字符"
    illegal = set('<>:"/\\|?*')
    bad = sorted({ch for ch in cleaned if ch in illegal})
    if bad:
        return "名称不能包含 " + " ".join(bad)
    if sys.platform == "win32":
        stem = cleaned.split(".", 1)[0].upper()
        if stem in WINDOWS_RESERVED or cleaned.endswith((" ", ".")):
            return "Windows 名称不能以空格或点结尾，也不能使用系统保留名"
    if cleaned.casefold() != (original or "").casefold():
        lowered = {item.casefold() for item in sibling_names}
        if cleaned.casefold() in lowered:
            return "同级目录已存在同名文件夹"
    return ""


class FolderSelectorStore(QObject):
    changed = Signal()
    selectionChanged = Signal(str)
    confirmed = Signal(str)
    cancelled = Signal()
    editChanged = Signal()
    statusMessage = Signal(str)
    folderCreated = Signal(str, str)
    folderRenamed = Signal(str, str)
    revealRequested = Signal(str)

    def __init__(self, settings=None, gateway=None, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.fs = gateway or QtFileSystemGateway()
        self.root_path = ""
        self.root_label = ""
        self.nodes: dict[str, FolderNode] = {}
        self.labels: dict[str, str] = {}
        self.order: list[str] = []
        self.children: dict[Optional[str], list[str]] = {}
        self.query = ""
        self.selected_id: Optional[str] = None
        self.committed_path = ""
        self.expanded_ids: set[str] = set()
        self.pinned_ids: list[str] = []
        self.hidden_ids: set[str] = set()
        self.recent_ids: list[str] = []
        self.recent_roots: list[str] = []
        self.deleted_roots: set[str] = set()
        self.extra_ids: set[str] = set()
        self.edit = InlineEditState()
        self._block_signals = False
        if self.settings is not None:
            self.recent_roots = self._load_json_list("folderSelector/recentRoots")
            self.deleted_roots = set(self._load_json_list("folderSelector/deletedRoots"))

    # ---------- persistence ----------
    def _key(self, suffix: str) -> str:
        root = self.root_path or "default"
        return f"folderSelector/{suffix}/{normalized_path(root)}"

    def _load_json_list(self, key: str) -> list:
        if self.settings is None:
            return []
        try:
            raw = self.settings.value(key, "[]")
            value = json.loads(raw if isinstance(raw, str) else "[]")
            return [str(x) for x in value] if isinstance(value, list) else []
        except (TypeError, ValueError, OSError):
            return []

    def _save_json_list(self, key: str, values: list[str]) -> None:
        if self.settings is None:
            return
        try:
            self.settings.setValue(key, json.dumps(values, ensure_ascii=False))
            self.settings.sync()
        except (OSError, RuntimeError):
            pass

    def load_local_records(self) -> None:
        # Load raw path lists before the scanned tree exists.  They are
        # intersected with nodes after incremental scope population.
        self.pinned_ids = self._load_json_list(self._key("pins"))
        self.hidden_ids = set(self._load_json_list(self._key("hidden")))
        self.recent_ids = self._load_json_list("recent")
        self.expanded_ids = set(self._load_json_list(self._key("expanded")))
        self.changed.emit()

    def reconcile_records(self) -> None:
        known = set(self.nodes)
        self.pinned_ids = [p for p in self.pinned_ids if p in known]
        self.hidden_ids = {p for p in self.hidden_ids if p in known}
        self.recent_ids = [p for p in self.recent_ids if p in known]
        self.expanded_ids = {p for p in self.expanded_ids if p in known}

    def save_pins(self) -> None:
        self._save_json_list(self._key("pins"), self.pinned_ids)

    def save_hidden(self) -> None:
        self._save_json_list(self._key("hidden"), sorted(self.hidden_ids))

    def save_recent(self) -> None:
        self._save_json_list("recent", self.recent_ids[:12])

    def save_expanded(self) -> None:
        self._save_json_list(self._key("expanded"), sorted(self.expanded_ids))

    def add_recent_root(self, path: str, label: str = "") -> None:
        path = normalized_path(path) if path else ""
        if not path or path in self.deleted_roots:
            return
        same = {p.casefold() for p in self.recent_roots}
        if path.casefold() in same:
            self.recent_roots = [p for p in self.recent_roots if p.casefold() != path.casefold()]
        self.recent_roots.insert(0, path)
        self.recent_roots = self.recent_roots[:12]
        self._save_json_list("folderSelector/recentRoots", self.recent_roots)

    def remove_recent_root(self, path: str) -> None:
        target = normalized_path(path)
        self.recent_roots = [p for p in self.recent_roots if p.casefold() != target.casefold()]
        self._save_json_list("folderSelector/recentRoots", self.recent_roots)

    def delete_root_record(self, path: str) -> None:
        """Remove a root from the selector only; never touches disk files."""
        target = normalized_path(path)
        if not target:
            return
        self.deleted_roots.add(target)
        self.remove_recent_root(target)
        self.hidden_ids.add(target)
        self.save_hidden()
        self._save_json_list("folderSelector/deletedRoots", sorted(self.deleted_roots))

    def restore_root_record(self, path: str) -> None:
        target = normalized_path(path)
        self.deleted_roots.discard(target)
        self.hidden_ids.discard(target)
        self._save_json_list("folderSelector/deletedRoots", sorted(self.deleted_roots))
        self.save_hidden()
        self.add_recent_root(target)

    # ---------- index construction ----------
    def set_root(self, path: str, label: str = "") -> None:
        root = normalized_path(path) if path else ""
        if root != self.root_path:
            self.root_path = root
            self.root_label = label or Path(root).name if root else ""
            self.nodes.clear(); self.labels.clear(); self.order.clear(); self.children.clear()
            self.selected_id = None; self.committed_path = ""
            self.edit = InlineEditState()
            self.load_local_records()

    def clear_scopes(self) -> None:
        self.nodes.clear(); self.labels.clear(); self.order.clear(); self.children.clear()
        self.edit = InlineEditState()
        self.changed.emit(); self.editChanged.emit()

    def upsert_scope(self, label: str, path: str) -> None:
        if not path:
            self.root_label = label or self.root_label or "全部文件夹"
            if self.root_path:
                self._ensure_node(self.root_path, self.root_label, None, 0)
            self.changed.emit()
            return
        path = normalized_path(path)
        if not self.root_path:
            self.root_path = path
        self.labels[path] = label
        name = Path(path).name or path
        parent = self._parent_path(path)
        self._ensure_node(path, name, parent, len(self.order))
        self._rebuild_relationships()
        if path not in self.expanded_ids:
            # First-level roots are expanded by default; deeper nodes stay collapsed
            # unless they contain the current selection.
            if parent == self.root_path or parent is None:
                self.expanded_ids.add(path)
        self.changed.emit()

    def _ensure_node(self, path: str, name: str, parent: Optional[str], order: int) -> None:
        missing = not self.fs.path_exists(path)
        disabled = (not missing) and (not self.fs.can_access(path))
        self.nodes[path] = FolderNode(
            id=path, name=name, path=path, parent_id=parent, order=order,
            is_pinned=path in self.pinned_ids,
            is_expanded=path in self.expanded_ids,
            is_selectable=not disabled, is_disabled=disabled, is_missing=missing,
            detail_label=self.labels.get(path, ""),
            child_count=len(self.children.get(path, [])),
        )
        if path not in self.order:
            self.order.append(path)

    def _parent_path(self, path: str) -> Optional[str]:
        candidate = str(Path(path).parent)
        candidate = normalized_path(candidate)
        if candidate == path:
            return None
        if candidate in self.nodes or (self.root_path and Path(path).is_relative_to(Path(self.root_path)) and candidate == self.root_path):
            return candidate
        # Longest indexed prefix handles batched insertion where parent arrives later.
        prefixes = [p for p in self.order if path.casefold().startswith(p.casefold().rstrip("/\\") + os.sep)]
        return max(prefixes, key=len) if prefixes else (self.root_path or None)

    def _rebuild_relationships(self) -> None:
        self.children = {}
        for index, path in enumerate(self.order):
            parent = self._parent_path(path)
            self.nodes[path] = FolderNode(**{**self.nodes[path].__dict__, "parent_id": parent, "order": index})
            self.children.setdefault(parent, []).append(path)
        for sibling_ids in self.children.values():
            sibling_ids.sort(key=lambda p: self.nodes[p].name.casefold())
        for path, node in list(self.nodes.items()):
            self.nodes[path] = FolderNode(**{**node.__dict__, "child_count": len(self.children.get(path, []))})

    # ---------- query / traversal ----------
    def set_query(self, query: str) -> None:
        self.query = (query or "").strip().casefold()
        if self.query:
            for path in self.match_ids():
                self._expand_ancestors(path, emit=False)
        self.changed.emit()

    def match_ids(self) -> set[str]:
        if not self.query:
            return set(self.nodes)
        result = set()
        for path, node in self.nodes.items():
            haystack = f"{node.name} {node.detail_label} {path}".casefold()
            if self.query in haystack:
                result.add(path)
                self._collect_ancestors(path, result)
        return result

    def _collect_ancestors(self, path: str, bucket: set[str]) -> None:
        node = self.nodes.get(path)
        guard = 0
        while node and node.parent_id and guard < 64:
            bucket.add(node.parent_id)
            node = self.nodes.get(node.parent_id)
            guard += 1

    def _expand_ancestors(self, path: str, emit: bool = True) -> None:
        node = self.nodes.get(path)
        changed = False
        guard = 0
        while node and node.parent_id and guard < 64:
            if node.parent_id not in self.expanded_ids:
                self.expanded_ids.add(node.parent_id); changed = True
            node = self.nodes.get(node.parent_id); guard += 1
        if changed and emit:
            self.save_expanded(); self.changed.emit()

    def visible_rows(self) -> list[tuple[FolderNode, int]]:
        """Return flattened (node, depth) rows according to expansion/search."""
        allowed = self.match_ids() if self.query else None
        rows: list[tuple[FolderNode, int]] = []

        def walk(parent: Optional[str], depth: int) -> None:
            for path in self.children.get(parent, []):
                node = self.nodes.get(path)
                if node is None or path in self.hidden_ids:
                    continue
                if allowed is not None and path not in allowed:
                    continue
                rows.append((node, depth))
                expanded = self.query or path in self.expanded_ids
                if expanded:
                    walk(path, depth + 1)

        if self.root_path and self.root_path in self.nodes and self.root_path not in self.hidden_ids:
            root = self.nodes[self.root_path]
            if allowed is None or self.root_path in allowed:
                rows.append((root, 0))
                if self.query or self.root_path in self.expanded_ids:
                    walk(self.root_path, 1)
        else:
            walk(None, 0)
        return rows

    def pinned_rows(self) -> list[FolderNode]:
        return [self.nodes[p] for p in self.pinned_ids
                if p in self.nodes and p not in self.hidden_ids]

    # ---------- selection / commit ----------
    def select(self, path: str, commit: bool = False) -> None:
        if path and path not in self.nodes:
            return
        self.selected_id = path or None
        if path:
            self._push_recent(path)
            self._expand_ancestors(path)
        self.selectionChanged.emit(path or "")
        self.changed.emit()
        if commit:
            self.commit()

    def selected_path(self) -> str:
        return self.selected_id or ""

    def current_path(self) -> str:
        return self.committed_path

    def commit(self) -> None:
        path = self.selected_id or ""
        if path and path in self.hidden_ids:
            path = ""
        self.committed_path = path
        if path:
            self._push_recent(path)
        self.confirmed.emit(path)
        self.changed.emit()

    def cancel(self) -> None:
        selected = self.committed_path or None
        if selected not in self.nodes:
            selected = None
        self.selected_id = selected
        self.cancelled.emit()
        self.selectionChanged.emit(selected or "")
        self.changed.emit()

    def select_index(self, index: int, ordered_paths: list[str]) -> None:
        if index <= 0 or index >= len(ordered_paths):
            self.select("", commit=True)
        else:
            path = ordered_paths[index]
            self.select(path, commit=True)

    def _push_recent(self, path: str) -> None:
        if path in self.recent_ids:
            self.recent_ids.remove(path)
        self.recent_ids.insert(0, path)
        self.recent_ids = self.recent_ids[:12]
        self.save_recent()

    def fallback_parent_id(self) -> Optional[str]:
        candidates = [
            self.selected_id,
            *self.recent_ids,
            self.root_path,
            next(iter(self.order), None),
        ]
        for path in candidates:
            node = self.nodes.get(path or "")
            if node and not node.is_missing and not node.is_disabled and path not in self.hidden_ids:
                return path
        return None

    # ---------- expansion / pin / records ----------
    def toggle_expanded(self, path: str) -> None:
        if path in self.expanded_ids:
            self.expanded_ids.discard(path)
        else:
            self.expanded_ids.add(path)
        self.save_expanded(); self.changed.emit()

    def set_pinned(self, path: str, pinned: bool) -> None:
        if path not in self.nodes:
            return
        if pinned and path not in self.pinned_ids:
            self.pinned_ids.append(path)
        elif not pinned and path in self.pinned_ids:
            self.pinned_ids.remove(path)
        self.save_pins(); self.changed.emit()

    def reorder_pins(self, ordered: list[str]) -> None:
        valid = [p for p in ordered if p in self.nodes]
        self.pinned_ids = valid + [p for p in self.pinned_ids if p not in valid]
        self.save_pins(); self.changed.emit()

    def remove_record(self, path: str) -> None:
        if not path:
            return
        if path == self.root_path:
            self.delete_root_record(path)
        self.hidden_ids.add(path)
        self.pinned_ids = [p for p in self.pinned_ids if p != path]
        self.recent_ids = [p for p in self.recent_ids if p != path]
        self.save_hidden(); self.save_pins(); self.save_recent()
        if self.committed_path == path or self.selected_id == path:
            self.selected_id = self.committed_path = ""
            self.confirmed.emit("")
        self.changed.emit()
        self.statusMessage.emit("已从文件夹列表删除记录，磁盘上的原文件没有删除")

    def copy_path(self, path: str) -> None:
        self.fs.copy_text(path)
        self.statusMessage.emit("路径已复制")

    def reveal(self, path: str) -> None:
        if not self.fs.path_exists(path):
            self.statusMessage.emit("文件夹不存在，可选择“从选择器移除记录”")
            return
        try:
            self.fs.reveal(path)
            self.revealRequested.emit(path)
        except OSError as exc:
            self.statusMessage.emit(f"无法在文件管理器中显示：{exc}")

    # ---------- inline create / rename ----------
    def begin_create(self, parent_id: Optional[str] = None) -> None:
        parent_id = parent_id or self.fallback_parent_id()
        if not parent_id or parent_id not in self.nodes:
            self.statusMessage.emit("请先选择一个可用的父文件夹")
            return
        self.expanded_ids.add(parent_id)
        self.edit = InlineEditState(mode="create", parent_id=parent_id, draft="", error="")
        self.editChanged.emit(); self.changed.emit()

    def begin_rename(self, node_id: str) -> None:
        node = self.nodes.get(node_id)
        if not node or node_id == self.root_path:
            return
        self.edit = InlineEditState(mode="rename", node_id=node_id,
                                    draft=node.name, error="")
        self.editChanged.emit(); self.changed.emit()

    def update_draft(self, text: str) -> None:
        self.edit.draft = text
        if self.edit.error:
            self.edit.error = ""
            self.editChanged.emit()

    def cancel_edit(self) -> None:
        self.edit = InlineEditState()
        self.editChanged.emit(); self.changed.emit()

    def submit_edit(self) -> bool:
        edit = self.edit
        if not edit.active:
            return True
        name = edit.draft.strip()
        if edit.mode == "create":
            parent = self.nodes.get(edit.parent_id or "")
            if parent is None:
                self.cancel_edit(); return False
            siblings = [p.name for p in self.children.get(parent.id, [])]
            error = validate_folder_name(name, siblings)
            if error:
                edit.error = error; self.editChanged.emit(); return False
            try:
                new_path = self.fs.create_folder(parent.path, name)
            except FileExistsError:
                edit.error = "同级目录已存在同名文件夹"; self.editChanged.emit(); return False
            except PermissionError:
                edit.error = "没有在此目录新建文件夹的权限"; self.editChanged.emit(); return False
            except OSError as exc:
                edit.error = f"新建失败：{exc}"; self.editChanged.emit(); return False
            self.extra_ids.add(new_path)
            self.upsert_scope(name, new_path)
            self.expanded_ids.add(parent.id)
            self.selected_id = new_path
            self.edit = InlineEditState()
            self.editChanged.emit(); self.changed.emit()
            self.folderCreated.emit(parent.path, new_path)
            self.statusMessage.emit("文件夹已创建")
            return True

        if edit.mode == "rename":
            node = self.nodes.get(edit.node_id or "")
            if node is None:
                self.cancel_edit(); return False
            siblings = [n.name for pid in (node.parent_id,) for p in self.children.get(pid, []) if p != node.id]
            error = validate_folder_name(name, siblings, original=node.name)
            if error:
                edit.error = error; self.editChanged.emit(); return False
            try:
                new_path = self.fs.rename_folder(node.path, name)
            except FileExistsError:
                edit.error = "同级目录已存在同名文件夹"; self.editChanged.emit(); return False
            except PermissionError:
                edit.error = "没有重命名此文件夹的权限"; self.editChanged.emit(); return False
            except OSError as exc:
                edit.error = f"重命名失败，已保留原名称：{exc}"; self.editChanged.emit(); return False
            old_path = node.path
            self._replace_path(old_path, new_path, name)
            self.edit = InlineEditState()
            self.editChanged.emit(); self.changed.emit()
            self.folderRenamed.emit(old_path, new_path)
            self.statusMessage.emit("文件夹已重命名")
            return True
        return False

    def _replace_path(self, old: str, new: str, name: str) -> None:
        old_prefix = old.rstrip("/\\")
        new_prefix = new.rstrip("/\\")
        mappings = {old: new}
        for path in list(self.nodes):
            if path.startswith(old_prefix + os.sep):
                mappings[path] = new_prefix + path[len(old_prefix):]
        for old_path, new_path in mappings.items():
            node = self.nodes.pop(old_path, None)
            if node is None:
                continue
            data = {**node.__dict__, "id": new_path, "path": new_path}
            if old_path == old:
                data["name"] = name
            self.nodes[new_path] = FolderNode(**data)
            self.order = [mappings.get(p, p) for p in self.order]
            self.pinned_ids = [mappings.get(p, p) for p in self.pinned_ids]
            self.hidden_ids = {mappings.get(p, p) for p in self.hidden_ids}
            self.recent_ids = [mappings.get(p, p) for p in self.recent_ids]
            self.expanded_ids = {mappings.get(p, p) for p in self.expanded_ids}
            self.labels = {mappings.get(k, k): v for k, v in self.labels.items()}
            if self.selected_id == old_path:
                self.selected_id = new_path
            if self.committed_path == old_path:
                self.committed_path = new_path
        self._rebuild_relationships()
        self.save_pins(); self.save_hidden(); self.save_recent(); self.save_expanded()

    # ---------- row actions ----------
    def default_actions(self, node: FolderNode) -> list[FolderAction]:
        is_root = node.id == self.root_path
        pinned = node.id in self.pinned_ids
        return [
            FolderAction(FolderActionId.NEW_SUBFOLDER.value, "新建子文件夹",
                         enabled=not node.is_missing and not node.is_disabled),
            FolderAction(FolderActionId.RENAME.value, "重命名",
                         enabled=not is_root and not node.is_missing),
            FolderAction(FolderActionId.PIN.value if not pinned else FolderActionId.UNPIN.value,
                         "固定到顶部" if not pinned else "取消固定"),
            FolderAction(FolderActionId.COPY_PATH.value, "复制路径"),
            FolderAction(FolderActionId.REVEAL.value, "在文件管理器中显示",
                         enabled=not node.is_missing),
            FolderAction(FolderActionId.REMOVE_RECORD.value, "从列表删除（不删除原文件）",
                         visible=True),
            # Explicitly hidden: this app never deletes folders from the selector.
            FolderAction(FolderActionId.DELETE.value, "删除文件夹", visible=False),
        ]

    def perform_action(self, action_id: str, path: str) -> None:
        if action_id == FolderActionId.NEW_SUBFOLDER.value:
            self.begin_create(path)
        elif action_id == FolderActionId.RENAME.value:
            self.begin_rename(path)
        elif action_id == FolderActionId.PIN.value:
            self.set_pinned(path, True)
        elif action_id == FolderActionId.UNPIN.value:
            self.set_pinned(path, False)
        elif action_id == FolderActionId.COPY_PATH.value:
            self.copy_path(path)
        elif action_id == FolderActionId.REVEAL.value:
            self.reveal(path)
        elif action_id == FolderActionId.REMOVE_RECORD.value:
            self.remove_record(path)
        elif action_id == FolderActionId.DELETE.value:
            self.statusMessage.emit("文件夹选择器不执行真实删除")

    def snapshot(self) -> FolderSelectorSnapshot:
        return FolderSelectorSnapshot(
            root_path=self.root_path, query=self.query,
            selected_path=self.selected_path(), committed_path=self.committed_path,
            expanded_ids=set(self.expanded_ids), pinned_ids=list(self.pinned_ids),
            hidden_ids=set(self.hidden_ids), recent_ids=list(self.recent_ids), edit=self.edit,
        )
