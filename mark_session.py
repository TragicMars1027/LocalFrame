"""UI-owned mark snapshot with a FIFO disk writer. No GUI reads take the DB lock."""
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from dataclasses import replace
from itertools import islice
from PySide6.QtCore import QObject, Qt, Signal, QTimer
from archive_core import normalized_path


def read_card(db, card):
    return {path: db.get_state(card, path) for path in (None, *(f.path for f in card.files))}


class MarkSession(QObject):
    completed = Signal(object)
    notice = Signal(str)
    refreshed = Signal(object)
    directory_refreshed = Signal(int)
    idle = Signal()

    def __init__(self, db, states):
        super().__init__()
        self.db = db
        self.states = states
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mark-writer")
        self.pending = {}
        self.sequence = 0
        self._results = deque()
        self._projecting = False
        self._close_future = None
        self.completed.connect(self._settle, Qt.ConnectionType.QueuedConnection)

    def get_state(self, card, path=None):
        return self.states[card.key][path]

    def _project(self, card, path, field, value):
        states = self.states[card.key]
        for key in states if path is None else (path,):
            states[key] = replace(states[key], **{field: value})

    def set_field(self, card, field, value, path):
        self.sequence += 1
        seq = self.sequence
        self.pending[seq] = (card, path, field, value)
        self._project(card, path, field, value)
        self.writer.submit(self._persist, seq, card, path, field, value)
        return []

    def apply_to_card(self, card, field, value):
        return self.set_field(card, field, value, None)

    def apply_person_to_directory(self, cards, directory, person):
        self.sequence += 1
        seq = self.sequence
        self.pending[seq] = None  # One FIFO entry for this scan-owned card list.
        self.writer.submit(self._persist_directory, seq, cards, directory, person)

    def _persist_directory(self, seq, cards, directory, person):
        count, warnings, snapshots = 0, [], []
        try:
            count, warnings = self.db.apply_person_to_directory(cards, directory, person)
        except Exception as exc:
            warnings.append(f"批量写入失败：{exc}")
        try:
            target = normalized_path(directory)
            for card in cards:
                if normalized_path(card.directory) == target:
                    snapshots.append((card, read_card(self.db, card)))
        except Exception as exc:
            warnings.append(f"标记状态读取失败：{exc}")
        finally:
            self.completed.emit((seq, (count, iter(snapshots)), warnings))

    def _persist(self, seq, card, path, field, value):
        actual = None
        try:
            warnings = (self.db.apply_to_card(card, field, value) if path is None
                        else self.db.set_field(card, field, value, path))
        except Exception as exc:
            warnings = [f"{card.label}：标记写入失败：{exc}"]
            actual = read_card(self.db, card)
        finally:
            self.completed.emit((seq, actual, warnings))

    def _settle(self, result):
        self._results.append(result)
        if not self._projecting: self._drain_results()

    def _restore(self, seq, card, actual):
        self.states[card.key] = actual
        for later_seq, mark in self.pending.items():
            if later_seq > seq and mark and mark[0].key == card.key:
                self._project(*mark)

    def _drain_results(self):
        self._projecting = True
        while self._results:
            seq, actual, warnings = self._results[0]
            mark = self.pending[seq]
            if mark is None:
                count, snapshots = actual
                batch = list(islice(snapshots, 200))
                for card, states in batch:
                    self._restore(seq, card, states)
                if len(batch) == 200:
                    QTimer.singleShot(0, self._drain_results)
                    return
                self.directory_refreshed.emit(count)
            elif actual is not None:
                self._restore(seq, mark[0], actual)
                self.refreshed.emit(mark[0])
            self._results.popleft()
            del self.pending[seq]
            if warnings: self.notice.emit("；".join(warnings[:4]))
        self._projecting = False
        if not self.pending: self.idle.emit()

    def close(self):
        """Queue durable close after every submitted write; never wait on the caller thread."""
        if self._close_future is not None: return self._close_future
        self._close_future = self.writer.submit(self.db.close)
        self.writer.shutdown(wait=False)
        return self._close_future
