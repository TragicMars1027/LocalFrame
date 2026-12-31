"""Framework-neutral data contracts for the LocalFrame folder selector.

The Qt widgets depend on these small dataclasses rather than reaching into the
main window's catalog or scan worker.  Paths are normalized absolute strings.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional, Protocol


class FolderActionId(str, Enum):
    NEW_SUBFOLDER = "newSubfolder"
    RENAME = "rename"
    PIN = "pin"
    UNPIN = "unpin"
    COPY_PATH = "copyPath"
    REVEAL = "revealInFileManager"
    REMOVE_RECORD = "removeRecord"
    DELETE = "delete"  # Hidden by default; the app does not delete folders.


@dataclass(frozen=True)
class FolderNode:
    id: str
    name: str
    path: str
    parent_id: Optional[str] = None
    order: int = 0
    is_pinned: bool = False
    is_expanded: bool = True
    is_selectable: bool = True
    is_disabled: bool = False
    is_missing: bool = False
    child_count: int = 0
    media_count: int = 0
    detail_label: str = ""


@dataclass
class FolderAction:
    id: str
    label: str
    enabled: bool = True
    visible: bool = True
    destructive: bool = False
    shortcut: str = ""


@dataclass
class SelectionState:
    selected_folder_id: Optional[str] = None
    current_path: str = ""
    is_confirmed: bool = False
    committed_path: str = ""


@dataclass
class InlineEditState:
    mode: str = "none"  # none | create | rename
    parent_id: Optional[str] = None
    node_id: Optional[str] = None
    draft: str = ""
    error: str = ""

    @property
    def active(self) -> bool:
        return self.mode != "none"


@dataclass
class FolderSelectorSnapshot:
    root_path: str = ""
    query: str = ""
    selected_path: str = ""
    committed_path: str = ""
    expanded_ids: set[str] = field(default_factory=set)
    pinned_ids: list[str] = field(default_factory=list)
    hidden_ids: set[str] = field(default_factory=set)
    recent_ids: list[str] = field(default_factory=list)
    edit: InlineEditState = field(default_factory=InlineEditState)


class FileSystemGateway(Protocol):
    """Side-effect boundary. Tests can replace disk operations deterministically."""

    def path_exists(self, path: str) -> bool: ...
    def can_access(self, path: str) -> bool: ...
    def create_folder(self, parent_path: str, name: str) -> str: ...
    def rename_folder(self, path: str, new_name: str) -> str: ...
    def reveal(self, path: str) -> None: ...
    def copy_text(self, text: str) -> None: ...


ActionProvider = Callable[[FolderNode, "FolderSelectorSnapshot"], list[FolderAction]]
