"""FastFetch main window."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QDateTime, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QStackedWidget, QSystemTrayIcon, QToolButton, QVBoxLayout, QWidget)

from fastfetch import APP_NAME, TAGLINE, __version__
from fastfetch.config.settings import CATEGORIES, Settings
from fastfetch.core.categories import VIDEO, extension_of
from fastfetch.core.errors import DuplicateDownloadError, UnsupportedURLError
from fastfetch.database.models import ACTIVE_STATUSES, DownloadStatus
from fastfetch.gui.bridge import EngineBridge, error_text
from fastfetch.gui.download_details import TAB_CONNECTIONS, TAB_GENERAL, TAB_LOG, DetailsDialog
from fastfetch.gui.download_dialog import AddDownloadDialog, BatchAddDialog
from fastfetch.gui.download_table import (
    COL_NAME, COLUMNS, OPTIONAL_COLUMNS, DownloadFilterProxy, DownloadTableModel, RecordRole, make_table)
from fastfetch.gui.media_options_dialog import MediaOptionsDialog
from fastfetch.gui.settings_dialog import SettingsDialog
from fastfetch.gui.theme import stylesheet
from fastfetch.media.formatforge import AUDIO_FORMATS, SHARE, SHARE_LABEL, VIDEO_CONTAINERS, target_label
from fastfetch.utils.diagnostics import collect, format_report
from fastfetch.utils.logger import export_logs, get_logger
from fastfetch.utils.speed_calculator import format_size, format_speed

log = get_logger("gui")
ICON = Path(__file__).with_name("resources") / "fastfetch.png"
VIEWS = (("All downloads", "all", ""), ("Active & queued", "active", ""), ("Completed", "completed", ""),
         ("Paused", "paused", ""), ("Failed & cancelled", "failed", ""))


def open_path(path: str | Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def reveal_in_folder(path: str | Path) -> None:
    p = Path(path)
    if sys.platform == "win32" and p.exists():
        subprocess.Popen(["explorer", "/select,", str(p)])
    elif sys.platform == "darwin" and p.exists():
        subprocess.Popen(["open", "-R", str(p)])
    else:
        open_path(p.parent if p.is_file() else p)


class ScheduleDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Schedule download")
        form = QFormLayout(self)
        self.start_on = QCheckBox("Start at")
        self.start_at = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.pause_on = QCheckBox("Pause at")
        self.pause_at = QDateTimeEdit(QDateTime.currentDateTime().addSecs(7200))
        for w in (self.start_at, self.pause_at):
            w.setCalendarPopup(True)
        form.addRow(self.start_on, self.start_at)
        form.addRow(self.pause_on, self.pause_at)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def values(self) -> tuple[float | None, float | None]:
        return (self.start_at.dateTime().toSecsSinceEpoch() if self.start_on.isChecked() else None,
                self.pause_at.dateTime().toSecsSinceEpoch() if self.pause_on.isChecked() else None)


class MainWindow(QMainWindow):
    def __init__(self, bridge: EngineBridge, settings: Settings):
        super().__init__()
        self.bridge = bridge
        self.m = bridge.manager
        self.settings = settings
        self.dest_override: str | None = None
        self._statuses: dict[int, DownloadStatus] = {}
        self._detail_windows: dict[int, DetailsDialog] = {}
        self.setWindowTitle(f"{APP_NAME} — {TAGLINE}")
        self.setWindowIcon(QIcon(str(ICON)))
        self.resize(1320, 840)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 12, 16, 8)
        root.setSpacing(10)
        self._actions()
        root.addLayout(self._top_bar())
        root.addLayout(self._filter_row())
        root.addWidget(self._list(), 1)
        self.setCentralWidget(central)
        self.summary = QLabel()
        self.summary.setObjectName("Muted")
        self.statusBar().addPermanentWidget(self.summary)
        self.statusBar().showMessage("Ready")
        self._tray()

        bridge.recordAdded.connect(self._upsert)
        bridge.recordChanged.connect(self._upsert)
        bridge.recordDeleted.connect(self._removed)
        bridge.listChanged.connect(self.reload)
        bridge.eventLogged.connect(self._event_logged)
        bridge.externalRequest.connect(self._external)
        bridge.errorRaised.connect(lambda msg: QMessageBox.warning(self, APP_NAME, msg))

        self._restore_layout()
        self.reload()
        self._fast = QTimer(self)
        self._fast.timeout.connect(self._tick_progress)
        self._fast.start(250)
        self._slow = QTimer(self)
        self._slow.timeout.connect(self._tick_stats)
        self._slow.start(1000)
        self._tick_stats()

    # ------------------------------------------------------------------ layout
    # One row for the URL, one for filtering, then the list. Everything that
    # acts on a single download lives in its right-click menu.

    def _top_bar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(QIcon(str(ICON)).pixmap(28, 28))
        icon.setToolTip(f"{APP_NAME} — {TAGLINE}")
        row.addWidget(icon)
        self.url = QLineEdit()
        self.url.setObjectName("UrlInput")
        self.url.setPlaceholderText("Paste a file, video or audio link and press Enter…")
        self.url.setClearButtonEnabled(True)
        self.url.returnPressed.connect(lambda: self.analyze(show_dialog=False))
        row.addWidget(self.url, 1)
        self.download_btn = QPushButton("Download")
        self.download_btn.setObjectName("Primary")
        self.download_btn.clicked.connect(lambda: self.analyze(show_dialog=False))
        self.options_btn = QPushButton("Options…")
        self.options_btn.setToolTip("Inspect the link and choose name, folder, quality, connections…")
        self.options_btn.clicked.connect(lambda: self.analyze(show_dialog=True))
        settings_btn = QToolButton()
        settings_btn.setText("⚙")
        settings_btn.setToolTip("Settings")
        settings_btn.clicked.connect(self.open_settings)
        more_btn = QToolButton()
        more_btn.setText("⋯")
        more_btn.setToolTip("More")
        more_btn.setMenu(self._more_menu())
        more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.exit_btn = QPushButton("Exit")
        self.exit_btn.setToolTip(f"Stop downloads and close {APP_NAME} completely")
        self.exit_btn.clicked.connect(self.exit_app)
        for w in (self.download_btn, self.options_btn, settings_btn, more_btn, self.exit_btn):
            row.addWidget(w)
        return row

    def _more_menu(self) -> QMenu:
        more = QMenu(self)
        more.addAction(self.a_batch)
        more.addSeparator()
        more.addAction(self.a_pause_all)
        more.addAction(self.a_resume_all)
        more.addSeparator()
        more.addAction("Diagnostics…", self.show_diagnostics)
        more.addAction("Export logs…", self.export_logs)
        more.addAction("Switch dark/light theme", self.toggle_theme)
        more.addAction(f"About {APP_NAME}", self.about)
        return more

    def _filter_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.view = QComboBox()
        for label, kind, value in VIEWS:
            self.view.addItem(label, (kind, value))
        self.view.insertSeparator(self.view.count())
        for cat in CATEGORIES:
            self.view.addItem(cat, ("category", cat))
        self.view.currentIndexChanged.connect(self._view_changed)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._search_changed)
        row.addWidget(self.view)
        row.addWidget(self.search, 1)
        return row

    def _list(self) -> QWidget:
        self.model = DownloadTableModel(self)
        self.proxy = DownloadFilterProxy(self)
        self.table = make_table(self.model, self.proxy, self.settings.theme)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._selection_changed())
        self.table.doubleClicked.connect(lambda _: self._double_clicked())
        header = self.table.horizontalHeader()
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._column_menu)
        for col in OPTIONAL_COLUMNS:
            self.table.setColumnHidden(col, True)
        self.empty = QLabel("No downloads yet.\nPaste a link above and press Download.")
        self.empty.setObjectName("Empty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        return self.stack

    def _column_menu(self, pos) -> None:
        menu = QMenu(self)
        for col, name in enumerate(COLUMNS):
            if col == COL_NAME:
                continue
            a = menu.addAction(name)
            a.setCheckable(True)
            a.setChecked(not self.table.isColumnHidden(col))
            a.toggled.connect(lambda on, c=col: self.table.setColumnHidden(c, not on))
        menu.exec(self.table.horizontalHeader().mapToGlobal(pos))

    def _actions(self) -> None:
        def act(text, slot, shortcut=None):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            self.addAction(a)
            return a
        self.a_batch = act("Add multiple links…", self.batch_add, "Ctrl+N")
        self.a_start = act("Start / Resume", self.resume_selected, "Ctrl+R")
        self.a_pause = act("Pause", self.pause_selected, "Ctrl+P")
        self.a_cancel = act("Cancel", self.cancel_selected)
        self.a_retry = act("Retry", self.retry_selected)
        self.a_delete = act("Delete…", self.delete_selected, "Del")
        self.a_open = act("Open file", self.open_file)
        self.a_folder = act("Show in folder", self.open_folder)
        self.a_pause_all = act("Pause all", lambda: self.bridge.call(self.m.pause_all))
        self.a_resume_all = act("Resume all", lambda: self.bridge.call(self.m.resume_all))
        self.a_details = act("Details…", lambda: self.show_details(), "Ctrl+I")
        act("Settings", self.open_settings, "Ctrl+,")
        self.a_exit = act(f"Exit {APP_NAME}", self.exit_app, "Ctrl+Q")
        for text, key, delta in (("Move up in queue", "Ctrl+Up", -1), ("Move down in queue", "Ctrl+Down", 1)):
            act(text, lambda _=False, d=delta: self._each(lambda rid: self.m.move(rid, d)), key)

    def _tray(self) -> None:
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(QIcon(str(ICON)), self)
            menu = QMenu()
            menu.addAction("Show FastFetch", self.bring_to_front)
            menu.addAction(self.a_pause_all)
            menu.addAction(self.a_resume_all)
            menu.addSeparator()
            menu.addAction(self.a_exit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger
                                        and self.bring_to_front())
            self.tray.setToolTip(f"{APP_NAME} — {TAGLINE}")
            self.tray.show()

    # ------------------------------------------------------------------ layout state

    def _restore_layout(self) -> None:
        qs = QSettings(APP_NAME, APP_NAME)
        geometry = qs.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        columns = qs.value("columns")
        if columns is not None:
            self.table.horizontalHeader().restoreState(columns)

    def _save_layout(self) -> None:
        qs = QSettings(APP_NAME, APP_NAME)
        qs.setValue("geometry", self.saveGeometry())
        qs.setValue("columns", self.table.horizontalHeader().saveState())

    # ------------------------------------------------------------------ details windows

    def show_details(self, rid: int | None = None, tab: int = TAB_GENERAL) -> None:
        if rid is None:
            rec = self._selected_record()
            if rec is None:
                return
            rid = rec.id
        dlg = self._detail_windows.get(rid)
        if dlg is None:
            try:
                rec = self.bridge.record(rid)
            except Exception:
                return
            dlg = DetailsDialog(rid, self.settings.theme, self)
            dlg.destroyed.connect(lambda _=None, r=rid: self._detail_windows.pop(r, None))
            self._detail_windows[rid] = dlg
            dlg.update_from(rec, self.bridge.latest_progress.get(rid), self.bridge.call_sync(self.m.events, rid))
        dlg.panel.setCurrentIndex(tab)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _event_logged(self, rid: int, message: str) -> None:
        dlg = self._detail_windows.get(rid)
        if dlg is not None:
            dlg.panel.append_event(rid, message)

    def _double_clicked(self) -> None:
        rec = self._selected_record()
        if rec is None:
            return
        if rec.status == DownloadStatus.COMPLETED:
            self.open_file()
        else:
            self.show_details(rec.id)

    # ------------------------------------------------------------------ data

    def reload(self) -> None:
        recs = self.bridge.records()
        self._statuses = {r.id: r.status for r in recs}
        self.model.reset(recs)
        self._update_empty()
        self._selection_changed()

    def _upsert(self, rid: int) -> None:
        try:
            rec = self.bridge.record(rid)
        except Exception:
            return
        before = self._statuses.get(rid)
        self._statuses[rid] = rec.status
        self.model.upsert(rec)
        self._update_empty()
        dlg = self._detail_windows.get(rid)
        if dlg is not None:
            dlg.update_from(rec, self.bridge.latest_progress.get(rid))
        if rid in self.selected_ids():
            self._update_actions()
        if before is not None and before != rec.status and self.tray is not None:
            if rec.status == DownloadStatus.COMPLETED:
                self.tray.showMessage("Download complete", rec.display_name, QSystemTrayIcon.MessageIcon.Information,
                                      4000)
            elif rec.status == DownloadStatus.FAILED:
                self.tray.showMessage("Download failed", f"{rec.display_name}\n{rec.last_error or ''}",
                                      QSystemTrayIcon.MessageIcon.Warning, 6000)

    def _removed(self, rid: int) -> None:
        dlg = self._detail_windows.pop(rid, None)
        if dlg is not None:
            dlg.close()
        self.model.remove(rid)
        self._statuses.pop(rid, None)
        self._update_empty()
        self._selection_changed()

    def _update_empty(self) -> None:
        if self.model.rowCount() == 0:
            self.empty.setText("No downloads yet.\nPaste a link above and press Download.")
            self.stack.setCurrentWidget(self.empty)
        elif self.proxy.rowCount() == 0:
            self.empty.setText("No downloads match this view.")
            self.stack.setCurrentWidget(self.empty)
        else:
            self.stack.setCurrentWidget(self.table)

    def _view_changed(self, _index: int = 0) -> None:
        data = self.view.currentData()
        if not data:  # separator row
            return
        self.proxy.set_view(*data)
        self._update_empty()

    def _search_changed(self, text: str) -> None:
        self.proxy.set_search(text)
        self._update_empty()

    def _tick_progress(self) -> None:
        self.model.apply_progress(self.bridge.latest_progress)
        for rid, dlg in list(self._detail_windows.items()):
            row = self.model._index.get(rid)
            if row is None:
                continue
            rec = self.model.rows[row]
            if rec.status in ACTIVE_STATUSES:
                dlg.update_from(rec, self.bridge.latest_progress.get(rid))

    def _tick_stats(self) -> None:
        self.bridge.call(self.m.stats, on_done=self._show_stats, on_error=lambda e: None)

    def _show_stats(self, st: dict) -> None:
        parts = [f"{st['active']} downloading", f"{st['queued']} queued"]
        if st["failed"]:
            parts.append(f"{st['failed']} failed")
        parts.append(format_speed(st["speed"]))
        if st["disk_free"] is not None:
            parts.append(f"{format_size(st['disk_free'])} free")
        self.summary.setText("  ·  ".join(parts))

    # ------------------------------------------------------------------ selection

    def selected_ids(self) -> list[int]:
        rows = {i.row() for i in self.table.selectionModel().selectedRows()}
        return [self.proxy.index(r, 0).data(RecordRole).id for r in sorted(rows)]

    def _selected_record(self):
        rows = self.table.selectionModel().selectedRows()
        return rows[0].data(RecordRole) if rows else None

    def _selection_changed(self) -> None:
        self._update_actions()

    def _update_actions(self) -> None:
        rec = self._selected_record()
        st = rec.status if rec else None
        has = rec is not None
        self.a_start.setEnabled(has and st in (DownloadStatus.PAUSED, DownloadStatus.FAILED, DownloadStatus.CANCELLED,
                                               DownloadStatus.SCHEDULED))
        self.a_pause.setEnabled(has and st in (DownloadStatus.DOWNLOADING, DownloadStatus.QUEUED,
                                               DownloadStatus.SCHEDULED))
        self.a_cancel.setEnabled(has and st not in (DownloadStatus.COMPLETED, DownloadStatus.CANCELLED, None))
        self.a_retry.setEnabled(has and st in (DownloadStatus.FAILED, DownloadStatus.CANCELLED))
        self.a_delete.setEnabled(has)
        done = has and st == DownloadStatus.COMPLETED and bool(rec.final_path)
        self.a_open.setEnabled(done)
        self.a_folder.setEnabled(has)

    # ------------------------------------------------------------------ add flow

    def paste(self) -> None:
        text = QGuiApplication.clipboard().text().strip()
        if text:
            self.url.setText(text.splitlines()[0])

    def _busy(self, busy: bool, text: str = "") -> None:
        self.options_btn.setEnabled(not busy)
        self.download_btn.setEnabled(not busy)
        if busy:
            QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
            self.statusBar().showMessage(text)
        else:
            QApplication.restoreOverrideCursor()

    def analyze(self, show_dialog: bool) -> None:
        url = self.url.text().strip()
        if not url:
            QMessageBox.information(self, APP_NAME, "Paste a link to a file, video or audio first.")
            return
        self._busy(True, "Analyzing URL…")
        self.bridge.call(self.m.analyze, url,
                         on_done=lambda a: self._analysis_ready(a, show_dialog),
                         on_error=lambda e: self._analysis_failed(url, e))

    def _analysis_failed(self, url: str, err: BaseException) -> None:
        self._busy(False)
        self.statusBar().showMessage("Analysis failed")
        if isinstance(err, UnsupportedURLError):
            answer = QMessageBox.question(self, APP_NAME, f"{error_text(err)}\n\nDownload it as a normal file instead?")
            if answer == QMessageBox.StandardButton.Yes:
                self._add(url, {"engine": "fastcore", "dest_dir": self.dest_override})
            return
        QMessageBox.warning(self, "Cannot analyze this URL", error_text(err))

    def _analysis_ready(self, analysis, show_dialog: bool) -> None:
        self._busy(False)
        self.statusBar().showMessage(f"Analyzed: {analysis.filename or analysis.url}")
        if analysis.engine == "mediacore":
            dlg = MediaOptionsDialog(analysis, self.settings, self.dest_override, self)
        elif show_dialog:
            dlg = AddDownloadDialog(analysis, self.settings, self.dest_override, self)
        else:
            self._add(analysis.url, {"engine": "fastcore", "dest_dir": self.dest_override, "category": analysis.category,
                                     "filename": None})
            return
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._add(analysis.url, dlg.values())

    def _add(self, url: str, kwargs: dict) -> None:
        kwargs = {k: v for k, v in kwargs.items() if v is not None or k == "filename"}

        def failed(err):
            if isinstance(err, DuplicateDownloadError):
                again = QMessageBox.question(self, "Duplicate download", f"{err.message}\n\nAdd it again anyway?")
                if again == QMessageBox.StandardButton.Yes:
                    self._add(url, {**kwargs, "allow_duplicate": True})
                return
            QMessageBox.warning(self, "Could not add download", error_text(err))

        def done(rec):
            self.url.clear()
            self.statusBar().showMessage(f"Added: {rec.display_name}")
        self.bridge.call(self.m.add, url, on_done=done, on_error=failed, **kwargs)

    def batch_add(self) -> None:
        dlg = BatchAddDialog(self.settings, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        urls = dlg.url_list()
        if not urls:
            return

        def done(result):
            added, errors = result
            msg = f"Added {len(added)} download(s)."
            if errors:
                msg += "\n\nNot added:\n" + "\n".join(f"• {u}: {e}" for u, e in errors[:20])
                QMessageBox.warning(self, APP_NAME, msg)
            else:
                self.statusBar().showMessage(msg)
        self.bridge.call(self.m.add_many, urls, on_done=done, **dlg.values())

    def _external(self, msg: dict) -> None:
        self.bring_to_front()
        if msg.get("action") == "add" and msg.get("url"):
            self.url.setText(msg["url"])
            self.statusBar().showMessage(f"Link received from {msg.get('source', 'another app')}")
            self.analyze(show_dialog=True)

    def bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------------ actions

    def _each(self, fn) -> None:
        for rid in self.selected_ids():
            self.bridge.call(fn, rid)

    def resume_selected(self) -> None:
        self._each(self.m.resume)

    def pause_selected(self) -> None:
        self._each(self.m.pause)

    def cancel_selected(self) -> None:
        self._each(self.m.cancel)

    def retry_selected(self) -> None:
        self._each(self.m.retry)

    def delete_selected(self) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Delete downloads")
        box.setText(f"Remove {len(ids)} download(s) from the list?")
        also = QCheckBox("Also delete the downloaded file(s) from disk")
        box.setCheckBox(also)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        for rid in ids:
            self.bridge.call(self.m.delete, rid, delete_files=also.isChecked())

    def open_file(self) -> None:
        rec = self._selected_record()
        if rec and rec.final_path and Path(rec.final_path).exists():
            open_path(rec.final_path)
        elif rec:
            QMessageBox.information(self, APP_NAME, "The file is not available (not finished, moved or deleted).")

    def open_folder(self) -> None:
        rec = self._selected_record()
        if rec:
            target = rec.final_path if rec.final_path and Path(rec.final_path).exists() else rec.dest_dir
            Path(rec.dest_dir).mkdir(parents=True, exist_ok=True)
            reveal_in_folder(target)

    def rename_selected(self) -> None:
        rec = self._selected_record()
        if not rec:
            return
        name, ok = QInputDialog.getText(self, "Rename", "New file name:", text=rec.display_name)
        if ok and name.strip():
            self.bridge.call(self.m.rename, rec.id, name.strip())

    def speed_limit_selected(self) -> None:
        rec = self._selected_record()
        if not rec:
            return
        kb, ok = QInputDialog.getInt(self, "Speed limit", "Limit in KB/s (0 = unlimited):", rec.speed_limit // 1024,
                                     0, 10_000_000)
        if ok:
            self.bridge.call(self.m.set_speed_limit, rec.id, kb * 1024)

    def schedule_selected(self) -> None:
        rec = self._selected_record()
        if not rec:
            return
        dlg = ScheduleDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            start, pause = dlg.values()
            self.bridge.call(self.m.set_schedule, rec.id, start, pause)

    def convert_selected(self, target: str) -> None:
        rec = self._selected_record()
        if not rec:
            return
        self.statusBar().showMessage(f"Converting to {target_label(target)}…")
        self.bridge.call(self.m.convert, rec.id, target,
                         on_done=lambda p: self.statusBar().showMessage(f"Converted copy saved: {p}"),
                         on_error=lambda e: QMessageBox.warning(self, "Conversion failed",
                                                                f"{error_text(e)}\n\nThe original file was kept."))

    def _context_menu(self, pos) -> None:
        rec = self._selected_record()
        if rec is None:
            return
        menu = QMenu(self)
        if rec.status == DownloadStatus.COMPLETED:
            menu.addAction(self.a_open)
        for a in (self.a_start, self.a_pause, self.a_retry):
            if a.isEnabled():
                menu.addAction(a)
        menu.addAction(self.a_folder)
        if rec.status == DownloadStatus.COMPLETED and extension_of(rec.final_path or "") in VIDEO:
            menu.addAction(f"Make {SHARE_LABEL}", lambda: self.convert_selected(SHARE))
        menu.addSeparator()
        details = menu.addMenu("Details")
        details.addAction("General", lambda: self.show_details(rec.id, TAB_GENERAL))
        details.addAction("Connections", lambda: self.show_details(rec.id, TAB_CONNECTIONS))
        details.addAction("Log", lambda: self.show_details(rec.id, TAB_LOG))
        more = menu.addMenu("More")
        more.addAction("Rename…", self.rename_selected)
        prio = more.addMenu("Priority")
        for label, value in (("High", 10), ("Normal", 0), ("Low", -10)):
            prio.addAction(label, lambda v=value: self._each(lambda rid: self.m.set_priority(rid, v)))
        more.addAction("Move up in queue", lambda: self._each(lambda rid: self.m.move(rid, -1)))
        more.addAction("Move down in queue", lambda: self._each(lambda rid: self.m.move(rid, 1)))
        more.addAction("Speed limit…", self.speed_limit_selected)
        more.addAction("Schedule…", self.schedule_selected)
        more.addAction("Copy link", lambda: QGuiApplication.clipboard().setText(rec.url))
        if rec.status == DownloadStatus.COMPLETED:
            conv = more.addMenu("Convert a copy to")
            for t in (*AUDIO_FORMATS, *VIDEO_CONTAINERS):
                conv.addAction(t.upper(), lambda t=t: self.convert_selected(t))
        menu.addSeparator()
        if self.a_cancel.isEnabled():
            menu.addAction(self.a_cancel)
        menu.addAction(self.a_delete)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------ settings & tools

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec() != QDialog.DialogCode.Accepted or dlg.result_settings is None:
            return
        new = dlg.result_settings
        try:
            new.save()
        except OSError as exc:
            QMessageBox.warning(self, APP_NAME, f"Settings could not be saved: {exc}")
        theme_changed = new.theme != self.settings.theme
        self.settings = new
        self.bridge.call(self.m.apply_settings, new)
        if theme_changed:
            self.apply_theme(new.theme)
        self.statusBar().showMessage("Settings saved. Network and FFmpeg changes apply to new downloads/restart.")

    def apply_theme(self, theme: str) -> None:
        QApplication.instance().setStyleSheet(stylesheet(theme))
        for dlg in self._detail_windows.values():
            dlg.panel.segments.theme = theme
        delegate = self.table.itemDelegateForColumn(3)
        if delegate is not None:
            delegate.theme = theme
        self.table.viewport().update()

    def toggle_theme(self) -> None:
        self.settings.theme = "light" if self.settings.theme == "dark" else "dark"
        self.settings.save()
        self.apply_theme(self.settings.theme)

    def _diagnostics(self) -> dict:
        ffm = getattr(self.m.formatforge, "ffm", None)
        report = collect(ffm)
        if self.m.media is not None:
            report["extractor_version"] = self.m.media.extractor_version
            report["compatibility"] = self.m.media.registry.table(self.m.media.extractor_version)
        report["http_engine"] = self.m.client.transport.name
        return report

    def show_diagnostics(self) -> None:
        report = self._diagnostics()
        text = format_report(report)
        text += f"\n\nHTTP engine: {report['http_engine']}"
        if "compatibility" in report:
            text += f"\nExtractor (yt-dlp): {report.get('extractor_version') or 'not installed'}\n\nWebsite support:"
            for row in report["compatibility"]:
                text += f"\n  {row['platform']:12s} {row['status']:9s} {row['content']}"
        dlg = QDialog(self)
        dlg.setWindowTitle("Diagnostics")
        dlg.resize(680, 520)
        lay = QVBoxLayout(dlg)
        view = QPlainTextEdit(text)
        view.setReadOnly(True)
        lay.addWidget(view)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        dlg.exec()

    def export_logs(self) -> None:
        default = str(Path.home() / f"FastFetch-logs-{time.strftime('%Y%m%d-%H%M%S')}.zip")
        path, _ = QFileDialog.getSaveFileName(self, "Export logs", default, "Zip archive (*.zip)")
        if not path:
            return
        try:
            out = export_logs(Path(path), diagnostics=self._diagnostics())
            self.statusBar().showMessage(f"Logs exported to {out}")
        except OSError as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not export logs: {exc}")

    def about(self) -> None:
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<b>{APP_NAME} {__version__}</b><br>{TAGLINE}<br><br>"
                          "FastCore · SmartSplit · HyperCache · MediaCore · FormatForge<br><br>"
                          "Free and open source under the MIT License.<br>"
                          "Only download content you are authorized to access — see RESPONSIBLE_USE.md.")

    def exit_app(self) -> None:
        """Close the window (asking first if downloads are running) and end the process."""
        if self.close():
            QApplication.exit(0)  # even if another window or dialog is still open

    def closeEvent(self, event) -> None:
        try:
            active = self.bridge.call_sync(self.m.active_ids)
        except Exception:  # a stuck engine must not prevent exiting
            log.exception("could not ask the engine for active downloads")
            active = []
        if active:
            answer = QMessageBox.question(
                self, "Exit FastFetch", f"{len(active)} download(s) are running. They will be stopped and "
                + ("resumed next time FastFetch starts." if self.settings.resume_on_startup else "left paused.")
                + "\n\nExit now?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._save_layout()
        if self.tray is not None:
            self.tray.hide()
        event.accept()

