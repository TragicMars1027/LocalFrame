"""Hover submenu with a predictive "mouse intent cone".

The cone is the triangle between the cursor position when a submenu opens and
the two corners of the submenu edge nearest the parent menu.  While the cursor
is travelling through that triangle towards the open submenu, neighbouring
parent actions do not steal the submenu.  Leaving the cone switches
immediately; dwelling inside it for ``CONE_DELAY_MS`` switches after the delay.

Keyboard and touch handling are intentionally untouched: this object only
intercepts mouse-move routing.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QCursor, QPolygonF
from PySide6.QtWidgets import QMenu

CONE_DELAY_MS = 300


class PredictiveMenu(QMenu):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cone: QPolygonF | None = None
        self._anchor = QPointF()
        self._mouse_pos: QPointF | None = None
        self._inside_cone = False
        self._pending_action = None
        self._open_submenu: QMenu | None = None
        self._cone_timer = QTimer(self)
        self._cone_timer.setSingleShot(True)
        self._cone_timer.setInterval(CONE_DELAY_MS)
        self._cone_timer.timeout.connect(self._commit_pending_hover)

    # ---- submenu / cone geometry ----
    def addMenu(self, menu):  # type: ignore[override]
        child = super().addMenu(menu)
        if isinstance(child, QMenu):
            child.aboutToShow.connect(lambda m=child: self._arm_for_submenu(m))
            child.aboutToHide.connect(self._reset_cone)
        return child

    def _arm_for_submenu(self, submenu: QMenu) -> None:
        self._open_submenu = submenu
        self._anchor = QPointF(self.mapFromGlobal(QCursor.pos()))
        self._mouse_pos = QPointF(self._anchor)
        # The submenu frame is not positioned until after aboutToShow.
        QTimer.singleShot(0, self._rebuild_cone)

    def _reset_cone(self, *_args) -> None:
        self._cone = None
        self._inside_cone = False
        self._pending_action = None
        self._cone_timer.stop()

    def _rebuild_cone(self) -> None:
        submenu = self._open_submenu
        if submenu is None or not submenu.isVisible():
            self._cone = None
            return
        self._cone = QPolygonF(self._triangle_for_open_submenu(self._anchor.toPoint()))

    def _triangle_for_open_submenu(self, anchor: QPoint):
        """Return anchor + the two corners of the submenu's nearest edge."""
        submenu = self._open_submenu
        if submenu is None:
            return []
        top_left = self.mapFromGlobal(submenu.mapToGlobal(submenu.rect().topLeft()))
        bottom_left = self.mapFromGlobal(submenu.mapToGlobal(submenu.rect().bottomLeft()))
        top_right = self.mapFromGlobal(submenu.mapToGlobal(submenu.rect().topRight()))
        bottom_right = self.mapFromGlobal(submenu.mapToGlobal(submenu.rect().bottomRight()))
        # Submenu opens to the right: its left edge is nearest; otherwise right.
        if top_left.x() >= anchor.x():
            near_a, near_b = top_left, bottom_left
        else:
            near_a, near_b = top_right, bottom_right
        return [QPointF(anchor), QPointF(near_a), QPointF(near_b)]

    def _cone_contains(self, pos) -> bool:
        if self._cone is None or self._cone.count() < 3:
            return False
        return self._cone.containsPoint(QPointF(pos), Qt.FillRule.OddEvenFill)

    # ---- mouse routing ----
    def mouseMoveEvent(self, event):
        # Never alter synthesized touch input or keyboard-driven behaviour.
        try:
            if event.source() == Qt.MouseEventSource.MouseEventSynthesizedByQt:
                super().mouseMoveEvent(event)
                return
        except AttributeError:
            pass

        pos = event.position() if hasattr(event, "position") else QPointF(event.pos())
        self._mouse_pos = QPointF(pos)
        if self._cone is None:
            self._rebuild_cone()

        candidate = self.actionAt(event.pos())
        route = self._route_hover(pos, candidate)
        if route == "defer":
            event.accept()
            return
        super().mouseMoveEvent(event)

    def _route_hover(self, pos, candidate) -> str:
        """Decide whether a hover candidate is deferred by the cone.

        Returns ``"defer"`` when native hover switching must be suppressed,
        otherwise ``"native"`` (immediate switching is allowed).
        """
        if self._cone is None or not self._cone_contains(pos):
            self._inside_cone = False
            self._pending_action = None
            self._cone_timer.stop()
            return "native"

        self._inside_cone = True
        active = self.activeAction()
        if candidate is None or candidate is active:
            self._pending_action = None
            self._cone_timer.stop()
            return "native"

        # A different parent item was entered while travelling to the submenu:
        # wait for the dwell delay instead of switching immediately.
        self._pending_action = candidate
        if not self._cone_timer.isActive():
            self._cone_timer.start()
        return "defer"

    def _commit_pending_hover(self) -> None:
        action = self._pending_action
        self._cone_timer.stop()
        self._pending_action = None
        if action is None:
            return
        # If the cursor left the cone before the timer fired, the outside move
        # path has already handled immediate switching; do not override it.
        if self._mouse_pos is not None and not self._cone_contains(self._mouse_pos):
            return
        self.setActiveAction(action)

    def leaveEvent(self, event):
        self._reset_cone()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._reset_cone()
        super().hideEvent(event)
