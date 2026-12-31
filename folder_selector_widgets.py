"""Native Qt folder tree for LocalFrame.

The widget intentionally keeps a QComboBox-like compatibility surface
(``count/addItem/findData/currentData/currentIndexChanged``) so MainWindow's
batched scan population and scope restore logic stay unchanged.

Visual rule: tree rows are text-first.  Hover uses a weak translucent fill,
selected rows use accent text only; there is no solid selected pill.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QLabel,
    QLineEdit,
    QMenu,
    QStyledItemDelegate,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from archive_core import normalized_path
from folder_selector_models import FolderAction, FolderActionId, FolderNode
from folder_selector_store import FolderSelectorStore, QtFileSystemGateway, validate_folder_name


PATH_ROLE = Qt.ItemDataRole.UserRole
KIND_ROLE = Qt.ItemDataRole.UserRole + 1
LABEL_ROLE = Qt.ItemDataRole.UserRole + 2


class FolderNameDialog(QDialog):
    """Small inline-validation dialog used for create/rename.

    Validation errors remain visible and the editor is not closed.  The app
    does not use a blocking native input box because it cannot keep an error
    beside the draft.
    """

    def __init__(self, title: str, label: str, initial: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("folderNameDialog")
        self.setWindowTitle(title)
        self.setMinimumWidth(340)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(10)

        caption = QLabel(label)
        caption.setObjectName("section")
        layout.addWidget(caption)

        self.editor = QLineEdit(initial)
        self.editor.selectAll()
        layout.addWidget(self.editor)

        self.error_label = QLabel("")
        self.error_label.setObjectName("formError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._validator = None

    def set_validator(self, validator) -> None:
        self._validator = validator

    def value(self) -> str:
        return self.editor.text().strip()

    def _accept_if_valid(self) -> None:
        if self._validator is not None:
            error = self._validator(self.value())
            if error:
                self.error_label.setText(error)
                self.error_label.show()
                self.editor.setFocus()
                return
        self.accept()


class FolderRowActions(QMenu):
    """Action injection point for one folder row.

    FolderRow does not own branch logic.  Callers provide FolderAction values;
    this menu only renders them and reports the selected action id.
    """

    actionChosen = Signal(str)

    def __init__(self, actions: list[FolderAction], parent=None):
        super().__init__(parent)
        self.setObjectName("folderRowMenu")
        for action in actions:
            if not action.visible:
                continue
            item = QAction(action.label, self)
            item.setEnabled(action.enabled)
            if action.destructive:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            item.triggered.connect(
                lambda _checked=False, action_id=action.id: self.actionChosen.emit(action_id)
            )
            self.addAction(item)


class FolderRow(QTreeWidgetItem):
    """Tree row bound to a folder id and display fields only."""

    def __init__(self, node: FolderNode, parent: QTreeWidgetItem | QTreeWidget):
        super().__init__(parent, [node.name])
        self.folder_id = node.id
        self.folder_path = node.path
        self.setData(0, PATH_ROLE, node.path)
        self.setData(0, KIND_ROLE, "folder")
        self.setToolTip(0, node.path)
        if not node.is_selectable or node.is_disabled:
            self.setFlags(Qt.ItemFlag.ItemIsEnabled)
        else:
            self.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
        if node.is_missing:
            muted = QColor(150, 154, 168, 150)
            self.setForeground(0, QBrush(muted))

    # QListWidgetItem-compatible single-column access used by MainWindow.
    def text(self, column: int = 0) -> str:
        return super().text(column)

    def setText(self, *args) -> None:
        if len(args) == 1:
            super().setText(0, args[0])
        else:
            super().setText(*args)

    def toolTip(self, column: int = 0) -> str:
        return super().toolTip(column)

    def setToolTip(self, *args) -> None:
        if len(args) == 1:
            super().setToolTip(0, args[0])
        else:
            super().setToolTip(*args)


class SelectionFooter(QFrame):
    """Embedded selection actions.

    LocalFrame applies scope immediately, so MainWindow does not add this
    footer.  It remains available for a future modal folder picker.  The
    latest sidebar design intentionally has no selected-path label here.
    """

    confirmed = Signal()
    cancelled = Signal()

    def __init__(self, parent=None, show_path: bool = False):
        super().__init__(parent)
        self.setObjectName("selectionFooter")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.path_label = QLabel("")
        self.path_label.setObjectName("muted")
        self.path_label.setWordWrap(True)
        self.path_label.setVisible(show_path)
        layout.addWidget(self.path_label)
        self.confirm_button = QLabel("确认选择")
        self.cancel_button = QLabel("取消")
        for label in (self.confirm_button, self.cancel_button):
            label.setObjectName("footerTextAction")
            layout.addWidget(label)
        self.confirm_button.mouseReleaseEvent = lambda _event: self.confirmed.emit()
        self.cancel_button.mouseReleaseEvent = lambda _event: self.cancelled.emit()

    def set_path(self, path: str) -> None:
        self.path_label.setText(path)
        self.path_label.setVisible(bool(path))


class FolderTreeDelegate(QStyledItemDelegate):
    """Draw small text-state disclosure chevrons without image assets."""

    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        if not index.model().hasChildren(index):
            return
        view = self.parent()
        expanded = bool(view and view.isExpanded(index))
        color = QColor("#dc4c68") if option.state & QStyle.StateFlag.State_Selected else QColor(132, 138, 154)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x = option.rect.left() - 11
        y = option.rect.center().y()
        if expanded:
            painter.drawLine(x - 3, y - 1, x, y + 2)
            painter.drawLine(x, y + 2, x + 3, y - 1)
        else:
            painter.drawLine(x - 1, y - 3, x + 2, y)
            painter.drawLine(x + 2, y, x - 1, y + 3)
        painter.restore()


class FolderBrowser(QTreeWidget):
    """Scrollable folder tree.  Selection and menu intent leave via signals."""

    folderActivated = Signal(str)
    actionRequested = Signal(str, str)
    statusMessage = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("scopeTree")
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setUniformRowHeights(True)
        self.setIndentation(14)
        self.setAnimated(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setItemDelegate(FolderTreeDelegate(self))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_context_menu)
        self.currentItemChanged.connect(self._on_current_changed)

    def _on_current_changed(self, current: QTreeWidgetItem, _previous) -> None:
        if current is None:
            return
        path = current.data(0, PATH_ROLE)
        if isinstance(path, str):
            self.folderActivated.emit(path)

    def wheelEvent(self, event) -> None:
        # The folder tree owns vertical wheel input while hovered.  Accepting
        # at both scroll boundaries prevents the outer sidebar scroll area from
        # moving unrelated controls.
        scrollbar = self.verticalScrollBar()
        delta_y = event.angleDelta().y() if hasattr(event, "angleDelta") else 0
        if scrollbar is not None and delta_y:
            step = max(3, scrollbar.singleStep() * 3)
            scrollbar.setValue(scrollbar.value() - int(delta_y / 120 * step))
        event.accept()

    def _open_context_menu(self, position) -> None:
        item = self.itemAt(position)
        if item is None:
            return
        path = item.data(0, PATH_ROLE)
        if not path:
            return
        actions = self.actions_for_path(path)
        menu = FolderRowActions(actions, self)
        menu.actionChosen.connect(
            lambda action_id, folder_path=path: self.actionRequested.emit(action_id, folder_path)
        )
        menu.exec(self.viewport().mapToGlobal(position))

    def actions_for_path(self, path: str) -> list[FolderAction]:
        raise NotImplementedError


class FolderTreeSelector(FolderBrowser):
    """Tree implementation with QComboBox-compatible MainWindow adapter."""

    currentIndexChanged = Signal(int)
    folderCreated = Signal(str, str)
    folderRenamed = Signal(str, str)
    scanRequested = Signal(str)

    def __init__(self, settings=None, gateway: Optional[FileSystemGateway] = None, parent=None):
        super().__init__(parent)
        self.store = FolderSelectorStore(settings=settings, gateway=gateway, parent=self)
        self._root = ""
        self._paths: list[str] = []
        self._media_paths: set[str] = set()
        self._local_paths: set[str] = set()
        self._items: dict[str, QTreeWidgetItem] = {}
        self._recent_paths: set[str] = set()
        self._counts: dict[str, int] = {}
        self._all_count: Optional[int] = None
        self._all_label = "全部文件夹"
        self._block_tree_signal = False
        self._interactive_expansion = False
        self._accent = QColor("#dc4c68")
        self.store.statusMessage.connect(self.statusMessage)
        self.actionRequested.connect(self._perform_action)
        self.folderActivated.connect(self._emit_flat_index)
        self.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.itemExpanded.connect(self._on_item_expanded)
        self._create_all_item()
        self._rebuild_recent_section()

    # ---------- QComboBox-like adapter ----------
    def count(self) -> int:
        return len(self._paths) + 1

    def addItem(self, label: str, data=None, count: Optional[int] = None) -> None:
        path = normalized_path(data) if data else ""
        if not path:
            self._all_label = label
            if count is not None:
                self._all_count = int(count)
            self._render_all_item()
            return
        if count is not None:
            self._counts[path] = int(count)
        if path not in self._paths:
            self._paths.append(path)
        self._media_paths.add(path)
        self.store.upsert_scope(label, path)
        self._ensure_path(path, label)
        self._apply_row_state(path)
        self._expand_ancestors(path)

    def set_counts(self, counts) -> None:
        """Attach image counts shown in parentheses after each folder name."""
        self._counts = {
            normalized_path(path): int(count) for path, count in (counts or {}).items() if path
        }
        for path, item in self._items.items():
            if path:
                self._apply_item_text(path, item)

    def _display_text(self, base: str, path: str) -> str:
        count = self._counts.get(normalized_path(path))
        return f"{base} ({count})" if count is not None else base

    def _apply_item_text(self, path: str, item: QTreeWidgetItem) -> None:
        base = item.data(0, LABEL_ROLE)
        if not isinstance(base, str) or not base:
            base = item.text(0)
            item.setData(0, LABEL_ROLE, base)
        text = self._display_text(base, path)
        if item.text(0) != text:
            item.setText(0, text)

    def _render_all_item(self) -> None:
        item = self._items.get("")
        if item is None:
            return
        text = self._all_label
        if self._all_count is not None:
            text = f"{self._all_label} ({self._all_count})"
        if item.text(0) != text:
            item.setText(0, text)

    def clear(self) -> None:
        self._paths.clear()
        self._media_paths.clear()
        self._items.clear()
        self._recent_paths.clear()
        self._counts.clear()
        self._all_count = None
        self._all_label = "全部文件夹"
        self._block_tree_signal = True
        super().clear()
        self._create_all_item()
        self._rebuild_recent_section()
        self._block_tree_signal = False
        for path in sorted(self._local_paths):
            self._ensure_path(path)
            self._apply_row_state(path)

    def item(self, index: int) -> Optional[QTreeWidgetItem]:
        if index == 0:
            return self._items.get("")
        if 1 <= index <= len(self._paths):
            return self._items.get(self._paths[index - 1])
        return None

    def currentData(self) -> str:
        item = super().currentItem()
        if item is None:
            return ""
        path = item.data(0, PATH_ROLE)
        kind = item.data(0, KIND_ROLE)
        if kind in {"recentHeader", "recent"}:
            return ""
        if not isinstance(path, str) or path in self.store.hidden_ids:
            return ""
        return path

    def currentText(self) -> str:
        item = super().currentItem()
        return item.text(0) if item is not None else ""

    def currentIndex(self) -> int:
        path = self.currentData()
        if not path:
            return 0
        try:
            return self._paths.index(path) + 1
        except ValueError:
            return -1

    def findData(self, data) -> int:
        target = normalized_path(data) if data else ""
        if not target:
            return 0
        try:
            return self._paths.index(target) + 1
        except ValueError:
            return -1

    def setCurrentIndex(self, index: int) -> None:
        item = self.item(index)
        if item is None:
            item = self._items.get("")
        if item is not None:
            self.setCurrentItem(item)
            self.scrollToItem(item)

    def select_path(self, path) -> bool:
        """Select a folder by normalized path, including ancestor-only folders."""
        target = normalized_path(path) if path else ""
        item = self._items.get(target)
        if item is None:
            return False
        self.setCurrentItem(item)
        self.scrollToItem(item)
        return True

    def set_accent(self, color) -> None:
        self._accent = QColor(color)
        self.viewport().update()

    def sync_pill(self) -> None:
        """Compatibility no-op: text tree has no animated selection pill."""

    def population_complete(self) -> None:
        self.store.reconcile_records()
        for path in self._items:
            if path:
                self._apply_row_state(path)
        self._sort_all_children()
        if self._root and self._root not in self.store.deleted_roots:
            self.store.add_recent_root(self._root)
        self._rebuild_recent_section()

    def restore_root_record(self, path: str) -> None:
        self.store.restore_root_record(path)
        self._rebuild_recent_section()

    def content_height(self) -> int:
        row_height = max(30, self.fontMetrics().height() + 14)
        recent_rows = len(self._recent_paths) + (1 if self._recent_paths else 0)
        visible = min(10, max(2, self.count() + recent_rows))
        return visible * row_height + 8

    # ---------- root/tree construction ----------
    def set_root(self, root: str, label: str = "") -> None:
        normalized = normalized_path(root) if root else ""
        if normalized == self._root:
            return
        self._root = normalized
        self._local_paths.clear()
        self.store.set_root(normalized, label)
        self.clear()

    def _create_all_item(self) -> None:
        node = FolderNode(id="", name=self._all_label, path="", parent_id=None)
        item = FolderRow(node, self)
        item.setData(0, KIND_ROLE, "all")
        self._items[""] = item
        self._render_all_item()
        self.expandItem(item)

    def _rebuild_recent_section(self) -> None:
        # Recent roots are lightweight history records, not part of the
        # batched current-catalog scope count.
        for index in range(self.topLevelItemCount() - 1, -1, -1):
            item = self.topLevelItem(index)
            if item.data(0, KIND_ROLE) in {"recentHeader", "recent"}:
                self.takeTopLevelItem(index)
        self._recent_paths.clear()

        active_key = os.path.normcase(self._root.rstrip("\\/")) if self._root else ""
        roots = []
        for path in self.store.recent_roots:
            if not path or path in self.store.deleted_roots:
                continue
            if active_key and os.path.normcase(path.rstrip("\\/")) == active_key:
                continue
            roots.append(path)
        if not roots:
            return

        header = QTreeWidgetItem(["最近扫描"])
        header.setData(0, KIND_ROLE, "recentHeader")
        header.setFlags(Qt.ItemFlag.NoItemFlags)
        header.setForeground(0, QBrush(QColor(128, 134, 150, 170)))
        header_font = QFont(header.font(0))
        header_font.setWeight(QFont.Weight.DemiBold)
        header.setFont(0, header_font)
        self.addTopLevelItem(header)

        for path in roots:
            node = FolderNode(id=path, name=Path(path).name or path, path=path)
            item = FolderRow(node, self)
            item.setData(0, KIND_ROLE, "recent")
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            item.setToolTip(0, f"{path}\n双击重新扫描；右键可从列表删除，不会删除原文件")
            self.addTopLevelItem(item)
            self._recent_paths.add(path)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        path = item.data(0, PATH_ROLE)
        kind = item.data(0, KIND_ROLE)
        if kind == "recent" and isinstance(path, str):
            self.scanRequested.emit(path)

    def _display_name(self, path: str, fallback: str = "") -> str:
        if fallback:
            return fallback
        return Path(path).name or path

    def _ensure_path(self, path: str, label: str = "") -> QTreeWidgetItem:
        path = normalized_path(path)
        existing = self._items.get(path)
        if existing is not None:
            if label:
                existing.setData(0, LABEL_ROLE, label)
                self._apply_item_text(path, existing)
            return existing

        parent_item = self._parent_item_for(path)
        name = self._display_name(path, label)
        is_media = path in self._media_paths
        node = FolderNode(
            id=path,
            name=self._display_text(name, path),
            path=path,
            parent_id=parent_item.data(0, PATH_ROLE) if parent_item is not None else None,
            is_selectable=True,
            child_count=0,
        )
        item = FolderRow(node, parent_item or self)
        item.setData(0, LABEL_ROLE, name)
        self._apply_item_text(path, item)
        if not is_media and path not in self._local_paths:
            # Ancestor directories are structural groups; they remain
            # selectable because choosing any folder now filters its entire
            # subtree (the folder itself plus all descendant folders).
            item.setData(0, KIND_ROLE, "ancestor")
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            muted_font = QFont(item.font(0))
            muted_font.setWeight(QFont.Weight.Normal)
            item.setFont(0, muted_font)
        self._items[path] = item
        if parent_item is not None:
            self.expandItem(parent_item)
        self._apply_row_state(path)
        return item

    def _parent_item_for(self, path: str) -> Optional[QTreeWidgetItem]:
        if not self._root:
            return self._items.get("")
        root_norm = os.path.normcase(self._root.rstrip("\\/"))
        path_norm = os.path.normcase(path.rstrip("\\/"))
        if path_norm == root_norm:
            return self._items.get("")

        root_path = Path(self._root)
        try:
            relative = Path(path).relative_to(root_path)
        except ValueError:
            prefixes = [p for p in self._items if p and os.path.normcase(path).startswith(
                os.path.normcase(p.rstrip("\\/")) + os.sep
            )]
            parent_path = max(prefixes, key=len) if prefixes else ""
            return self._items.get(parent_path)

        current_path = root_path
        parent_item = self._ensure_path(self._root)
        for part in relative.parts[:-1]:
            current_path = current_path / part
            parent_item = self._ensure_path(normalized_path(current_path))
        return parent_item

    def mousePressEvent(self, event) -> None:
        self._interactive_expansion = True
        try:
            super().mousePressEvent(event)
        finally:
            self._interactive_expansion = False

    def mouseReleaseEvent(self, event) -> None:
        self._interactive_expansion = True
        try:
            super().mouseReleaseEvent(event)
        finally:
            self._interactive_expansion = False

    def keyPressEvent(self, event) -> None:
        self._interactive_expansion = True
        try:
            super().keyPressEvent(event)
        finally:
            self._interactive_expansion = False

    def _on_item_expanded(self, expanded_item: QTreeWidgetItem) -> None:
        if self._interactive_expansion:
            self._collapse_sibling_branches(expanded_item)

    def _collapse_sibling_branches(self, expanded_item: QTreeWidgetItem) -> None:
        """Collapse sibling branches at the same tree level."""
        parent = expanded_item.parent()
        count = parent.childCount() if parent is not None else self.topLevelItemCount()
        for index in range(count):
            sibling = parent.child(index) if parent is not None else self.topLevelItem(index)
            if sibling is not expanded_item and sibling.isExpanded():
                self.collapseItem(sibling)

    def _expand_ancestors(self, path: str) -> None:
        path = normalized_path(path)
        item = self._items.get(path)
        while item is not None:
            parent = item.parent()
            if parent is None:
                break
            self.expandItem(parent)
            parent_path = parent.data(0, PATH_ROLE)
            item = parent if isinstance(parent_path, str) and parent_path else None

    def _sort_all_children(self) -> None:
        def sort_recursive(parent: QTreeWidgetItem) -> None:
            children = [parent.child(i) for i in range(parent.childCount())]
            for child in children:
                sort_recursive(child)
            if len(children) <= 1:
                return
            parent_path = parent.data(0, PATH_ROLE) or ""
            pinned = set(self.store.pinned_ids)

            def key(child: QTreeWidgetItem):
                child_path = child.data(0, PATH_ROLE) or ""
                base = child.data(0, LABEL_ROLE) or child.text(0)
                return (child_path not in pinned, str(base).casefold())

            ordered = sorted(children, key=key)
            if [c.data(0, PATH_ROLE) for c in ordered] != [
                parent.child(i).data(0, PATH_ROLE) for i in range(parent.childCount())
            ]:
                for child in children:
                    parent.removeChild(child)
                for child in ordered:
                    parent.addChild(child)

        root = self.invisibleRootItem()
        for i in range(root.childCount()):
            sort_recursive(root.child(i))

    def _apply_row_state(self, path: str) -> None:
        item = self._items.get(path)
        if item is None or not path:
            return
        item.setHidden(path in self.store.hidden_ids)
        font = QFont(item.font(0))
        font.setBold(path in self.store.pinned_ids)
        item.setFont(0, font)
        if path in self.store.pinned_ids:
            item.setForeground(0, QBrush(self._accent))
        else:
            item.setData(0, Qt.ItemDataRole.ForegroundRole, None)

    # ---------- selection ----------
    def _emit_flat_index(self, path: str) -> None:
        if self._block_tree_signal:
            return
        if not path or path in self.store.hidden_ids:
            index = 0
        else:
            index = self.findData(path)
            if index < 0:
                # A manually created/ancestor path is not part of the scanned
                # flat scope list; keep the external filter on All folders.
                index = 0
        self.currentIndexChanged.emit(index)

    # ---------- row actions ----------
    def actions_for_path(self, path: str) -> list[FolderAction]:
        if path in self._recent_paths:
            return [
                FolderAction("scanRoot", "重新扫描此文件夹"),
                FolderAction(FolderActionId.COPY_PATH.value, "复制路径"),
                FolderAction(FolderActionId.REVEAL.value, "在文件管理器中显示"),
                FolderAction(FolderActionId.REMOVE_RECORD.value, "从列表删除（不删除原文件）"),
            ]
        node = self.store.nodes.get(path)
        if node is None:
            node = FolderNode(id=path, name=Path(path).name, path=path)
        actions = self.store.default_actions(node)
        # Renaming an indexed media folder can invalidate path-keyed marks.
        # Empty folders created in this session have no catalog records and
        # can safely be renamed before the first scan picks up media.
        safe_rename = path in self._local_paths
        for action in actions:
            if action.id == FolderActionId.RENAME.value and not safe_rename:
                action.enabled = False
        return actions

    def _perform_action(self, action_id: str, path: str) -> None:
        if action_id == "scanRoot":
            self.scanRequested.emit(path)
            return
        if action_id == FolderActionId.NEW_SUBFOLDER.value:
            self._create_folder(path)
            return
        if action_id == FolderActionId.RENAME.value:
            self._rename_local_folder(path)
            return
        if action_id == FolderActionId.PIN.value:
            self.store.perform_action(action_id, path)
            self._apply_row_state(path)
            self._sort_all_children()
            return
        if action_id == FolderActionId.UNPIN.value:
            self.store.perform_action(action_id, path)
            self._apply_row_state(path)
            self._sort_all_children()
            return
        if action_id == FolderActionId.REMOVE_RECORD.value:
            current = self.currentData()
            is_root_record = path == self._root or path in self._recent_paths
            if is_root_record:
                self.store.delete_root_record(path)
                self._rebuild_recent_section()
                if path == self._root and path in self._items:
                    self._apply_row_state(path)
            else:
                self.store.remove_record(path)
                self._apply_row_state(path)
            if current == path or is_root_record:
                self.setCurrentIndex(0)
                self.currentIndexChanged.emit(0)
            return
        self.store.perform_action(action_id, path)

    def _disk_siblings(self, parent_path: str) -> list[str]:
        try:
            with os.scandir(parent_path) as entries:
                return [e.name for e in entries if e.is_dir()]
        except OSError:
            parent_item = self._items.get(parent_path)
            names = []
            if parent_item is not None:
                for i in range(parent_item.childCount()):
                    names.append(parent_item.child(i).text(0))
            return names

    def _create_folder(self, parent_path: str) -> None:
        parent_path = parent_path or self._root
        if not parent_path:
            self.statusMessage.emit("请先选择一个文件夹")
            return
        dialog = FolderNameDialog("新建子文件夹", "文件夹名称", "", self)
        dialog.set_validator(lambda name: self._validate_and_create(parent_path, name))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name = dialog.value()
            new_path = normalized_path(str(Path(parent_path) / name))
            self._local_paths.add(new_path)
            self.store.upsert_scope(name, new_path)
            self._ensure_path(new_path, name)
            self._expand_ancestors(new_path)
            self.setCurrentItem(self._items[new_path])
            self.folderCreated.emit(parent_path, new_path)
            self.statusMessage.emit("文件夹已创建；放入照片后重新扫描即可纳入素材筛选")

    def _validate_and_create(self, parent_path: str, name: str) -> str:
        error = validate_folder_name(name, self._disk_siblings(parent_path))
        if error:
            return error
        target = Path(parent_path) / name
        try:
            target.mkdir(parents=False, exist_ok=False)
        except FileExistsError:
            return "同级目录已存在同名文件夹"
        except PermissionError:
            return "没有在此目录新建文件夹的权限"
        except OSError as exc:
            return f"新建失败：{exc}"
        return ""

    def _rename_local_folder(self, path: str) -> None:
        if path not in self._local_paths:
            self.statusMessage.emit("为避免评分、旗标和人物记录路径失配，已扫描文件夹暂不支持直接重命名")
            return
        old_name = Path(path).name
        dialog = FolderNameDialog("重命名文件夹", "新名称", old_name, self)

        def validate(new_name: str) -> str:
            siblings = self._disk_siblings(str(Path(path).parent))
            error = validate_folder_name(new_name, siblings, original=old_name)
            if error:
                return error
            try:
                Path(path).rename(Path(path).with_name(new_name))
            except FileExistsError:
                return "同级目录已存在同名文件夹"
            except PermissionError:
                return "没有重命名此文件夹的权限"
            except OSError as exc:
                return f"重命名失败：{exc}"
            return ""

        dialog.set_validator(validate)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_path = normalized_path(str(Path(path).with_name(dialog.value())))
        self._local_paths.discard(path)
        self._local_paths.add(new_path)
        item = self._items.pop(path, None)
        if item is not None:
            parent = item.parent() or self.invisibleRootItem()
            parent.removeChild(item)
        self._ensure_path(new_path, dialog.value())
        self.folderRenamed.emit(path, new_path)
        self.statusMessage.emit("文件夹已重命名")


# File-system gateway type is only used for constructor typing.
FileSystemGateway = QtFileSystemGateway
