"""Download table: model, filter/sort proxy and progress delegate."""

from __future__ import annotations

import datetime as dt

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QTableView

from fastfetch.database.models import ACTIVE_STATUSES, DownloadRecord, DownloadStatus
from fastfetch.gui.theme import palette
from fastfetch.utils.speed_calculator import format_eta, format_size, format_speed

COLUMNS = ("File name", "File size", "Downloaded", "Progress", "Speed", "Time left", "Status", "Category", "Date added")
COL_NAME, COL_SIZE, COL_DONE, COL_PROGRESS, COL_SPEED, COL_ETA, COL_STATUS, COL_CATEGORY, COL_DATE = range(9)
# Hidden by default to keep the list simple; right-click the header to show them.
OPTIONAL_COLUMNS = (COL_DONE, COL_CATEGORY, COL_DATE)
RecordRole = int(Qt.ItemDataRole.UserRole) + 1
SortRole = int(Qt.ItemDataRole.UserRole) + 2
_STATUS_ORDER = {s: i for i, s in enumerate((DownloadStatus.DOWNLOADING, DownloadStatus.PROCESSING,
                                              DownloadStatus.QUEUED, DownloadStatus.SCHEDULED, DownloadStatus.PAUSED,
                                              DownloadStatus.FAILED, DownloadStatus.CANCELLED,
                                              DownloadStatus.COMPLETED))}


class DownloadTableModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[DownloadRecord] = []
        self.progress: dict[int, object] = {}
        self._index: dict[int, int] = {}

    # ---------------------------------------------------------------- data mgmt

    def reset(self, records: list[DownloadRecord]) -> None:
        self.beginResetModel()
        self.rows = list(records)
        self._reindex()
        self.endResetModel()

    def _reindex(self) -> None:
        self._index = {r.id: i for i, r in enumerate(self.rows)}

    def upsert(self, rec: DownloadRecord) -> None:
        row = self._index.get(rec.id)
        if row is None:
            self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows))
            self.rows.append(rec)
            self._reindex()
            self.endInsertRows()
        else:
            self.rows[row] = rec
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))

    def remove(self, rid: int) -> None:
        row = self._index.get(rid)
        if row is None:
            return
        self.beginRemoveRows(QModelIndex(), row, row)
        self.rows.pop(row)
        self.progress.pop(rid, None)
        self._reindex()
        self.endRemoveRows()

    def apply_progress(self, latest: dict) -> None:
        for rid, p in list(latest.items()):
            row = self._index.get(rid)
            if row is None:
                continue
            self.progress[rid] = p
            rec = self.rows[row]
            if rec.status in ACTIVE_STATUSES:
                rec.downloaded = p.downloaded
                rec.total_size = p.total or rec.total_size
                self.dataChanged.emit(self.index(row, COL_SIZE), self.index(row, COL_ETA))

    def record_at(self, row: int) -> DownloadRecord:
        return self.rows[row]

    # ---------------------------------------------------------------- Qt API

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def _live(self, rec: DownloadRecord):
        return self.progress.get(rec.id) if rec.status in ACTIVE_STATUSES else None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        rec = self.rows[index.row()]
        col = index.column()
        live = self._live(rec)
        if role == RecordRole:
            return rec
        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_NAME:
                return rec.display_name
            if col == COL_SIZE:
                return format_size(rec.total_size) if rec.total_size is not None else "Unknown"
            if col == COL_DONE:
                return format_size(rec.downloaded)
            if col == COL_PROGRESS:
                pct = rec.progress
                return "" if pct is None else f"{pct:.1f}%"
            if col == COL_SPEED:
                return format_speed(live.speed) if live else ""
            if col == COL_ETA:
                return format_eta(live.eta) if live else ""
            if col == COL_STATUS:
                text = rec.status.label
                if live is not None and live.phase == "verifying":
                    text = "Verifying"
                return text
            if col == COL_CATEGORY:
                return rec.category
            if col == COL_DATE:
                return dt.datetime.fromtimestamp(rec.created_at).strftime("%Y-%m-%d %H:%M")
        if role == SortRole:
            if col == COL_NAME:
                return rec.display_name.lower()
            if col == COL_SIZE:
                return rec.total_size or 0
            if col == COL_DONE:
                return rec.downloaded
            if col == COL_PROGRESS:
                return rec.progress or 0.0
            if col == COL_SPEED:
                return live.speed if live else 0.0
            if col == COL_ETA:
                return live.eta if live and live.eta is not None else float("inf")
            if col == COL_STATUS:
                return _STATUS_ORDER.get(rec.status, 99)
            if col == COL_CATEGORY:
                return rec.category
            if col == COL_DATE:
                return rec.created_at
        if role == Qt.ItemDataRole.ToolTipRole:
            tip = f"{rec.display_name}\n{rec.url}"
            return f"{tip}\n\n{rec.last_error}" if rec.last_error else tip
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (COL_SIZE, COL_DONE, COL_SPEED, COL_ETA):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None


class DownloadFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.view_filter: tuple[str, str] = ("all", "")
        self.search = ""
        self.setSortRole(SortRole)

    def set_view(self, kind: str, value: str = "") -> None:
        self.view_filter = (kind, value)
        self.invalidateFilter()

    def set_search(self, text: str) -> None:
        self.search = text.strip().lower()
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent) -> bool:
        rec: DownloadRecord = self.sourceModel().record_at(source_row)
        kind, value = self.view_filter
        if kind == "active" and rec.status not in ACTIVE_STATUSES | {DownloadStatus.QUEUED, DownloadStatus.SCHEDULED}:
            return False
        if kind == "completed" and rec.status != DownloadStatus.COMPLETED:
            return False
        if kind == "failed" and rec.status not in (DownloadStatus.FAILED, DownloadStatus.CANCELLED):
            return False
        if kind == "paused" and rec.status != DownloadStatus.PAUSED:
            return False
        if kind == "category" and rec.category != value:
            return False
        if self.search and self.search not in f"{rec.display_name} {rec.url}".lower():
            return False
        return True


class ProgressDelegate(QStyledItemDelegate):
    def __init__(self, theme: str = "dark", parent=None):
        super().__init__(parent)
        self.theme = theme

    def paint(self, painter: QPainter, option, index) -> None:
        rec: DownloadRecord = index.data(RecordRole)
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        p = palette(self.theme)
        pct = rec.progress if rec else None
        r = QRectF(option.rect).adjusted(6, option.rect.height() / 2 - 3, -52, -(option.rect.height() / 2 - 3))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p["track"]))
        painter.drawRoundedRect(r, 3, 3)
        if pct:
            color = {DownloadStatus.FAILED: p["danger"], DownloadStatus.COMPLETED: p["success"],
                     DownloadStatus.PAUSED: p["warning"]}.get(rec.status, p["accent"])
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(r.left(), r.top(), r.width() * pct / 100.0, r.height()), 3, 3)
        painter.setPen(QColor(p["muted"]))
        painter.drawText(QRectF(option.rect).adjusted(0, 0, -6, 0),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         "" if pct is None else f"{pct:.0f}%")
        painter.restore()


def make_table(model: DownloadTableModel, proxy: DownloadFilterProxy, theme: str) -> QTableView:
    proxy.setSourceModel(model)
    view = QTableView()
    view.setModel(proxy)
    view.setSortingEnabled(True)
    view.sortByColumn(COL_DATE, Qt.SortOrder.DescendingOrder)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    view.setAlternatingRowColors(True)
    view.setShowGrid(False)
    view.setWordWrap(False)  # one line per download; full name in the tooltip
    view.setTextElideMode(Qt.TextElideMode.ElideMiddle)
    view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.verticalHeader().setVisible(False)
    view.verticalHeader().setDefaultSectionSize(34)
    view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    view.setItemDelegateForColumn(COL_PROGRESS, ProgressDelegate(theme, view))
    header = view.horizontalHeader()
    header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
    for col, width in ((COL_SIZE, 90), (COL_DONE, 95), (COL_PROGRESS, 150), (COL_SPEED, 95), (COL_ETA, 80),
                       (COL_STATUS, 100), (COL_CATEGORY, 120), (COL_DATE, 130)):
        header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        view.setColumnWidth(col, width)
    return view
