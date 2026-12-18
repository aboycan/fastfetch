"""Offscreen GUI smoke tests. Skipped when PySide6 is not installed."""

from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from fastfetch.config.settings import Settings  # noqa: E402
from fastfetch.core.runtime import ManagerRuntime, build_manager  # noqa: E402
from fastfetch.database.models import DownloadStatus  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    from fastfetch.gui.bridge import EngineBridge
    from fastfetch.gui.main_window import MainWindow
    monkeypatch.setattr(MainWindow, "_save_layout", lambda self: None)  # keep the user's own window layout
    settings = Settings(download_dir=str(tmp_path / "dl"), min_segment_size=64 * 1024)
    rt = ManagerRuntime(build_manager(settings, tmp_path / "ff.db")).start()
    w = MainWindow(EngineBridge(rt), settings)
    w.show()
    yield w
    w.close()
    rt.stop()


def pump(qapp, cond, timeout=20):
    t0 = time.monotonic()
    while not cond():
        qapp.processEvents()
        assert time.monotonic() - t0 < timeout
        time.sleep(0.02)


def test_window_downloads_a_file_and_shows_progress(qapp, window, server):
    f = server.add_random_file("gui.bin", 2_000_000, seed=77)
    window.url.setText(server.url("gui.bin"))
    window.analyze(show_dialog=False)
    pump(qapp, lambda: window.model.rowCount() == 1)
    rec = window.model.rows[0]
    pump(qapp, lambda: window.bridge.record(rec.id).status == DownloadStatus.COMPLETED)
    pump(qapp, lambda: window.model.rows[0].status == DownloadStatus.COMPLETED)
    assert window.model.rows[0].sha256 == f.sha256
    window.table.selectRow(0)
    qapp.processEvents()
    assert window.a_open.isEnabled()
    window.show_details(rec.id)
    dlg = window._detail_windows[rec.id]
    assert dlg.panel.labels["SHA-256"].text() == f.sha256


def test_dialogs_construct(qapp, tmp_path):
    from fastfetch.core.download_manager import Analysis
    from fastfetch.gui.download_dialog import AddDownloadDialog, BatchAddDialog
    from fastfetch.gui.media_options_dialog import MediaOptionsDialog
    from fastfetch.gui.settings_dialog import SettingsDialog
    from fastfetch.media.metadata import media_info_from_extractor
    from media_fixtures import youtube_like_info
    s = Settings(download_dir=str(tmp_path))
    a = Analysis("https://e.com/f.zip", "fastcore", "Archives", "f.zip", 100, "application/zip", True)
    assert AddDownloadDialog(a, s).values()["filename"] == "f.zip"
    assert BatchAddDialog(s).values()["start"] is True
    info = media_info_from_extractor("u", youtube_like_info("u"))
    md = MediaOptionsDialog(Analysis("u", "mediacore", "Videos", media=info), s)
    assert md.quality.count() == 5  # best, 1080, 720, 360, audio
    assert md.values()["media_options"]["quality"] == "best"
    sd = SettingsDialog(s)
    sd._accept()
    assert sd.result_settings.connections_per_file == 8


def test_download_list_fills_window_and_details_open_from_context_menu(qapp, window, server):
    from fastfetch.gui.download_details import TAB_LOG
    ids = []
    for i in range(12):
        server.add_random_file(f"many{i}.bin", 1000, seed=500 + i)
        ids.append(window.bridge.call_sync(window.m.add, server.url(f"many{i}.bin"), start=False).id)
    window.resize(1100, 720)
    pump(qapp, lambda: window.model.rowCount() >= 12)
    qapp.processEvents()
    row_h = window.table.verticalHeader().defaultSectionSize()
    assert window.table.viewport().height() >= 6 * row_h  # no details panel competing for space
    window.show_details(ids[0], TAB_LOG)
    dlg = window._detail_windows[ids[0]]
    assert dlg.isVisible() and dlg.panel.currentIndex() == TAB_LOG
    assert "Added" in dlg.panel.log.toPlainText()
    window.show_details(ids[0])  # reuses the open window
    assert len(window._detail_windows) == 1
    dlg.close()
    qapp.processEvents()
    assert ids[0] not in window._detail_windows


def test_exit_button_closes_window_and_app(qapp, window, monkeypatch):
    codes = []
    monkeypatch.setattr(QApplication, "exit", lambda code=0: codes.append(code))
    window.exit_btn.click()
    assert not window.isVisible() and codes == [0]


def test_exit_asks_while_downloads_are_running(qapp, window, server, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    codes, answers = [], [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QApplication, "exit", lambda code=0: codes.append(code))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    server.add_random_file("exit.bin", 4_000_000, seed=78)
    window.bridge.call_sync(window.m.add, server.url("exit.bin", rate=100_000))
    pump(qapp, lambda: window.bridge.call_sync(window.m.active_ids))
    window.exit_btn.click()
    assert window.isVisible() and codes == []  # "No" keeps the app and the download going
    assert window.bridge.call_sync(window.m.active_ids)
    window.exit_btn.click()
    assert not window.isVisible() and codes == [0]


def test_share_copy_is_offered_for_finished_videos_only(qapp, window, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QMenu
    from fastfetch.gui import main_window
    texts, converted = [], []

    class Menu(QMenu):
        def exec(self, *_):
            texts.append([a.text() for a in self.actions()])
            for a in self.actions():
                if "WhatsApp" in a.text():
                    a.trigger()
    monkeypatch.setattr(main_window, "QMenu", Menu)
    monkeypatch.setattr(window, "convert_selected", converted.append)
    for name, status in (("a.mp4", DownloadStatus.COMPLETED), ("a.zip", DownloadStatus.COMPLETED),
                         ("a.mp4", DownloadStatus.PAUSED)):
        rec = SimpleNamespace(id=1, status=status, final_path=str(tmp_path / name), url="u")
        monkeypatch.setattr(window, "_selected_record", lambda rec=rec: rec)
        window._context_menu(QPoint(0, 0))
    assert [any("WhatsApp" in t for t in menu) for menu in texts] == [True, False, False]
    assert converted == ["share"]
