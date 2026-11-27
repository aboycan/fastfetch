"""Dialogs for adding ordinary file downloads (single and batch)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDateTime
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from fastfetch.config.settings import CATEGORIES, CONNECTION_CHOICES, Settings
from fastfetch.utils.speed_calculator import format_size

PRIORITIES = (("High", 10), ("Normal", 0), ("Low", -10))


def folder_picker(initial: str, parent=None) -> tuple[QWidget, QLineEdit]:
    w = QWidget(parent)
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    edit = QLineEdit(initial)
    btn = QPushButton("Browse…")
    btn.clicked.connect(lambda: _pick(edit, w))
    lay.addWidget(edit, 1)
    lay.addWidget(btn)
    return w, edit


def _pick(edit: QLineEdit, parent) -> None:
    d = QFileDialog.getExistingDirectory(parent, "Choose destination folder", edit.text())
    if d:
        edit.setText(d)


class StartOptions(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.now = QRadioButton("Start now")
        self.paused = QRadioButton("Add paused")
        self.scheduled = QRadioButton("Start at")
        self.when = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.when.setCalendarPopup(True)
        self.when.setEnabled(False)
        group = QButtonGroup(self)
        for b in (self.now, self.paused, self.scheduled):
            group.addButton(b)
            lay.addWidget(b)
        lay.addWidget(self.when)
        lay.addStretch(1)
        self.now.setChecked(True)
        self.scheduled.toggled.connect(self.when.setEnabled)

    def values(self) -> dict:
        if self.scheduled.isChecked():
            return {"start": True, "scheduled_start": self.when.dateTime().toSecsSinceEpoch()}
        return {"start": self.now.isChecked()}


class AddDownloadDialog(QDialog):
    def __init__(self, analysis, settings: Settings, dest_override: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add download")
        self.setMinimumWidth(620)
        self.analysis = analysis
        self.settings = settings
        lay = QVBoxLayout(self)
        form = QFormLayout()
        url = QLabel(analysis.url)
        url.setWordWrap(True)
        form.addRow("URL:", url)
        self.filename = QLineEdit(analysis.filename or "")
        form.addRow("File name:", self.filename)
        size = format_size(analysis.size) if analysis.size is not None else "Unknown (server did not say)"
        form.addRow("Size:", QLabel(size))
        form.addRow("Type:", QLabel(analysis.content_type or "Unknown"))
        form.addRow("Resume / multi-connection:", QLabel("Supported" if analysis.accept_ranges else "Not supported"))
        self.category = QComboBox()
        self.category.addItems(CATEGORIES)
        self.category.setCurrentText(analysis.category)
        form.addRow("Category:", self.category)
        dest = dest_override or str(settings.folder_for_category(analysis.category))
        picker, self.dest = folder_picker(dest, self)
        self.category.currentTextChanged.connect(
            lambda c: dest_override is None and self.dest.setText(str(settings.folder_for_category(c))))
        form.addRow("Save to:", picker)
        self.connections = QComboBox()
        for c in CONNECTION_CHOICES:
            if c <= settings.max_connections_per_file:
                self.connections.addItem(str(c), c)
        self.connections.setCurrentText(str(settings.connections_per_file))
        self.connections.setEnabled(analysis.accept_ranges)
        form.addRow("Connections:", self.connections)
        self.priority = QComboBox()
        for label, value in PRIORITIES:
            self.priority.addItem(label, value)
        self.priority.setCurrentIndex(1)
        form.addRow("Priority:", self.priority)
        self.checksum = QLineEdit()
        self.checksum.setPlaceholderText("Optional SHA-256 published by the provider")
        form.addRow("Expected SHA-256:", self.checksum)
        self.start = StartOptions()
        form.addRow("When:", self.start)
        lay.addLayout(form)
        for w in analysis.warnings:
            note = QLabel(f"⚠ {w}")
            note.setWordWrap(True)
            note.setObjectName("Muted")
            lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Download")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("Primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def values(self) -> dict:
        v = {"filename": self.filename.text().strip() or None, "dest_dir": self.dest.text().strip() or None,
             "category": self.category.currentText(), "connections": self.connections.currentData(),
             "priority": self.priority.currentData(), "expected_sha256": self.checksum.text().strip() or None,
             "engine": "fastcore"}
        v.update(self.start.values())
        return v


class BatchAddDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add multiple URLs")
        self.setMinimumSize(640, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("One URL per line:"))
        self.urls = QPlainTextEdit()
        lay.addWidget(self.urls, 1)
        form = QFormLayout()
        picker, self.dest = folder_picker("", self)
        self.dest.setPlaceholderText("Automatic (by category)")
        form.addRow("Save to:", picker)
        self.start = StartOptions()
        form.addRow("When:", self.start)
        self.allow_dupes = QCheckBox("Add even if a URL is already in the list")
        form.addRow("", self.allow_dupes)
        lay.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def url_list(self) -> list[str]:
        return [u.strip() for u in self.urls.toPlainText().splitlines() if u.strip()]

    def values(self) -> dict:
        v = {"dest_dir": self.dest.text().strip() or None, "allow_duplicate": self.allow_dupes.isChecked()}
        v.update(self.start.values())
        return v


def existing_dir(path: str) -> bool:
    try:
        return Path(path).is_dir()
    except OSError:
        return False
