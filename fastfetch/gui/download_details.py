"""Download details (General / Connections / Log), shown in a window from the context menu."""

from __future__ import annotations

import datetime as dt
from urllib.parse import urlsplit

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QFrame, QHeaderView, QScrollArea, QLabel, QPlainTextEdit, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from fastfetch.database.models import DownloadRecord
from fastfetch.gui.widgets.visuals import SegmentBar
from fastfetch.utils.logger import redact
from fastfetch.utils.speed_calculator import format_eta, format_size, format_speed

_FIELDS = ("Source URL", "Domain", "Engine", "Status", "Destination", "Size", "Downloaded", "Remaining", "Speed",
           "Time left", "Connections", "Retries", "SHA-256", "Server response", "Media", "Last error")


class DownloadDetails(QTabWidget):
    def __init__(self, theme: str, parent=None):
        super().__init__(parent)
        self.current_id: int | None = None

        # The form is tall (one row per field); inside a scroll area it no
        # longer forces the splitter to keep the whole panel visible.
        self.setMinimumHeight(110)
        general = QWidget()
        form = QFormLayout(general)
        form.setContentsMargins(14, 12, 14, 12)
        self.labels: dict[str, QLabel] = {}
        for name in _FIELDS:
            lab = QLabel("–")
            lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.labels[name] = lab
            form.addRow(f"{name}:", lab)
        scroll = QScrollArea()
        scroll.setWidget(general)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.addTab(scroll, "General")

        conns = QWidget()
        lay = QVBoxLayout(conns)
        self.segment_caption = QLabel("Segments")
        self.segment_caption.setObjectName("Muted")
        self.segments = SegmentBar(theme)
        self.workers = QTableWidget(0, 2)
        self.workers.setHorizontalHeaderLabels(["Connection", "Speed"])
        self.workers.verticalHeader().setVisible(False)
        self.workers.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.segment_caption)
        lay.addWidget(self.segments)
        lay.addWidget(self.workers)
        self.addTab(conns, "Connections")

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.addTab(self.log, "Log")

    def show_record(self, rec: DownloadRecord | None, progress=None, events: list[dict] | None = None) -> None:
        if rec is None:
            self.current_id = None
            for lab in self.labels.values():
                lab.setText("–")
            self.segments.set_segments(0, [])
            self.workers.setRowCount(0)
            self.log.clear()
            return
        changed = rec.id != self.current_id
        self.current_id = rec.id
        L = self.labels
        L["Source URL"].setText(redact(rec.url))
        L["Domain"].setText(urlsplit(rec.normalized_url).hostname or "")
        L["Engine"].setText({"fastcore": "FastCore (HTTP/HTTPS)", "mediacore": "MediaCore (extractor)"}.get(
            rec.engine, rec.engine))
        L["Status"].setText(rec.status.label)
        L["Destination"].setText(rec.final_path or rec.dest_dir)
        L["Size"].setText(format_size(rec.total_size))
        L["Downloaded"].setText(format_size(rec.downloaded))
        L["Remaining"].setText(format_size(max(0, rec.total_size - rec.downloaded)) if rec.total_size else "Unknown")
        L["Speed"].setText(format_speed(progress.speed) if progress else "–")
        L["Time left"].setText(format_eta(progress.eta) if progress else "–")
        L["Connections"].setText(f"{progress.active_connections} active (limit {progress.connection_limit})"
                                 if progress else str(rec.connections))
        L["Retries"].setText(str(rec.retry_count + (progress.retries if progress else 0)))
        L["SHA-256"].setText(rec.sha256 or "–")
        server = (rec.transfer_state or {}).get("response_headers") or {}
        L["Server response"].setText("\n".join(f"{k}: {v}" for k, v in server.items()) or "–")
        media = rec.media_info or {}
        mtext = []
        if rec.extractor:
            mtext.append(f"Extractor {rec.extractor} {rec.extractor_version or ''}")
        if rec.media_options:
            mtext.append("Options: " + ", ".join(f"{k}={v}" for k, v in rec.media_options.items()))
        if media.get("converted_path"):
            mtext.append(f"Converted: {media['converted_path']}")
        L["Media"].setText("\n".join(mtext) or "–")
        L["Last error"].setText(rec.last_error or "–")
        if progress and progress.segments:
            self.segment_caption.setText(f"{len(progress.segments)} segment(s) — SmartSplit live map")
            self.segments.set_segments(progress.total, progress.segments)
        elif changed:
            segs = (rec.transfer_state or {}).get("segments") or []
            self.segment_caption.setText(f"{len(segs)} segment(s)" if segs else "Single stream / not segmented")
            self.segments.set_segments(rec.total_size, [(s["start"], s["end"], s["downloaded"], s.get("state", ""))
                                                        for s in segs])
        workers = sorted((progress.worker_speeds if progress else {}).items())
        self.workers.setRowCount(len(workers))
        for row, (wid, speed) in enumerate(workers):
            self.workers.setItem(row, 0, QTableWidgetItem(f"#{wid + 1}"))
            self.workers.setItem(row, 1, QTableWidgetItem(format_speed(speed)))
        if events is not None:
            self.log.setPlainText("\n".join(
                f"{dt.datetime.fromtimestamp(e['ts']).strftime('%H:%M:%S')}  {e['message']}" for e in events))
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def append_event(self, rid: int, message: str) -> None:
        if rid == self.current_id:
            self.log.appendPlainText(f"{dt.datetime.now().strftime('%H:%M:%S')}  {message}")


TAB_GENERAL, TAB_CONNECTIONS, TAB_LOG = 0, 1, 2


class DetailsDialog(QDialog):
    """Non-modal, live-updating details window for one download."""

    def __init__(self, rid: int, theme: str, parent=None):
        super().__init__(parent)
        self.rid = rid
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(680, 540)
        lay = QVBoxLayout(self)
        self.panel = DownloadDetails(theme)
        lay.addWidget(self.panel)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        lay.addWidget(buttons)

    def update_from(self, rec: DownloadRecord, progress=None, events: list[dict] | None = None) -> None:
        self.setWindowTitle(f"{rec.display_name} — Details")
        self.panel.show_record(rec, progress, events)
