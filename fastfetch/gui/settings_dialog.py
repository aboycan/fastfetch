"""Settings dialog."""

from __future__ import annotations

import copy

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit, QMessageBox,
    QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from fastfetch.config.settings import CATEGORIES, CONNECTION_CHOICES, Settings
from fastfetch.gui.download_dialog import folder_picker

BROWSERS = ("", "chrome", "edge", "firefox", "brave", "opera", "vivaldi", "chromium")


def _spin(lo: int, hi: int, value: int, suffix: str = "") -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setValue(value)
    if suffix:
        s.setSuffix(suffix)
    return s


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("FastFetch settings")
        self.setMinimumSize(640, 520)
        self.original = settings
        s = settings
        tabs = QTabWidget()

        g = QWidget()
        f = QFormLayout(g)
        picker, self.download_dir = folder_picker(s.download_dir, self)
        f.addRow("Default download folder:", picker)
        self.subfolders = QCheckBox("Use a sub-folder per category")
        self.subfolders.setChecked(s.use_category_subfolders)
        f.addRow("", self.subfolders)
        self.category_dirs: dict[str, QLineEdit] = {}
        for cat in CATEGORIES:
            w, edit = folder_picker(s.category_folders.get(cat, ""), self)
            edit.setPlaceholderText("Default")
            self.category_dirs[cat] = edit
            f.addRow(f"{cat} folder:", w)
        self.conflict = QComboBox()
        self.conflict.addItem("Keep both (rename new file)", "rename")
        self.conflict.addItem("Overwrite existing file", "overwrite")
        self.conflict.setCurrentIndex(0 if s.filename_conflict == "rename" else 1)
        f.addRow("If the file exists:", self.conflict)
        self.resume_startup = QCheckBox("Resume unfinished downloads when FastFetch starts")
        self.resume_startup.setChecked(s.resume_on_startup)
        f.addRow("", self.resume_startup)
        self.theme = QComboBox()
        self.theme.addItem("Dark", "dark")
        self.theme.addItem("Light", "light")
        self.theme.setCurrentIndex(0 if s.theme == "dark" else 1)
        f.addRow("Theme:", self.theme)
        tabs.addTab(g, "General")

        c = QWidget()
        f = QFormLayout(c)
        self.connections = QComboBox()
        for n in CONNECTION_CHOICES:
            self.connections.addItem(str(n), n)
        self.connections.setCurrentText(str(s.connections_per_file))
        f.addRow("Connections per file:", self.connections)
        self.max_conn = _spin(1, 32, s.max_connections_per_file)
        f.addRow("Maximum connections per file:", self.max_conn)
        self.per_host = _spin(1, 64, s.max_connections_per_host)
        f.addRow("Maximum connections per server:", self.per_host)
        self.simultaneous = _spin(1, 20, s.max_simultaneous_downloads)
        f.addRow("Simultaneous downloads:", self.simultaneous)
        self.retries = _spin(0, 50, s.retry_attempts)
        f.addRow("Retry attempts:", self.retries)
        self.auto_retries = _spin(0, 20, s.auto_retry_failed_downloads)
        f.addRow("Automatic re-queue of failed downloads:", self.auto_retries)
        self.dynamic = QCheckBox("Dynamic segmentation (SmartSplit)")
        self.dynamic.setChecked(s.dynamic_segmentation)
        f.addRow("", self.dynamic)
        self.adaptive = QCheckBox("Reduce connections when a server throttles")
        self.adaptive.setChecked(s.adaptive_connections)
        f.addRow("", self.adaptive)
        self.resume = QCheckBox("Resume support")
        self.resume.setChecked(s.resume_support)
        f.addRow("", self.resume)
        self.min_seg = _spin(64, 65536, s.min_segment_size // 1024, " KB")
        f.addRow("Minimum segment size:", self.min_seg)
        self.global_limit = _spin(0, 10_000_000, s.global_speed_limit // 1024, " KB/s")
        self.global_limit.setSpecialValueText("Unlimited")
        f.addRow("Global speed limit:", self.global_limit)
        self.per_limit = _spin(0, 10_000_000, s.per_download_speed_limit // 1024, " KB/s")
        self.per_limit.setSpecialValueText("Unlimited")
        f.addRow("Default per-download limit:", self.per_limit)
        tabs.addTab(c, "Connections")

        n = QWidget()
        f = QFormLayout(n)
        self.connect_timeout = QDoubleSpinBox()
        self.connect_timeout.setRange(1, 300)
        self.connect_timeout.setValue(s.connect_timeout)
        self.connect_timeout.setSuffix(" s")
        f.addRow("Connection timeout:", self.connect_timeout)
        self.read_timeout = QDoubleSpinBox()
        self.read_timeout.setRange(1, 600)
        self.read_timeout.setValue(s.read_timeout)
        self.read_timeout.setSuffix(" s")
        f.addRow("Read timeout:", self.read_timeout)
        self.user_agent = QLineEdit(s.user_agent)
        f.addRow("User-Agent:", self.user_agent)
        self.backend = QComboBox()
        for label, val in (("Automatic", "auto"), ("httpx", "httpx"), ("Python standard library", "stdlib")):
            self.backend.addItem(label, val)
        self.backend.setCurrentIndex(self.backend.findData(s.http_backend))
        f.addRow("HTTP engine:", self.backend)
        self.proxy = QLineEdit(s.proxy_url)
        self.proxy.setPlaceholderText("http://host:port (empty = none)")
        f.addRow("Proxy:", self.proxy)
        self.system_proxy = QCheckBox("Use the system proxy when no proxy is set")
        self.system_proxy.setChecked(s.use_system_proxy)
        f.addRow("", self.system_proxy)
        self.verify_tls = QCheckBox("Verify HTTPS certificates (recommended)")
        self.verify_tls.setChecked(s.verify_tls)
        f.addRow("", self.verify_tls)
        self.block_private = QCheckBox("Block redirects from websites into my local network")
        self.block_private.setChecked(s.block_private_redirects)
        f.addRow("", self.block_private)
        tabs.addTab(n, "Network")

        m = QWidget()
        f = QFormLayout(m)
        self.ffmpeg = QLineEdit(s.ffmpeg_path)
        self.ffmpeg.setPlaceholderText("Automatic (bundled or PATH)")
        f.addRow("FFmpeg path:", self.ffmpeg)
        self.ffprobe = QLineEdit(s.ffprobe_path)
        self.ffprobe.setPlaceholderText("Automatic (bundled or PATH)")
        f.addRow("FFprobe path:", self.ffprobe)
        self.quality = QComboBox()
        for label, val in (("Best that plays on any device", "best"), ("Highest resolution (may need VLC)", "max"),
                           ("2160p", "2160"), ("1440p", "1440"), ("1080p", "1080"),
                           ("720p", "720"), ("480p", "480"), ("360p", "360"), ("Audio only", "audio")):
            self.quality.addItem(label, val)
        self.quality.setCurrentIndex(max(0, self.quality.findData(s.media_default_quality)))
        f.addRow("Preferred quality:", self.quality)
        self.merge = QComboBox()
        for v in ("mp4", "mkv", "webm"):
            self.merge.addItem(v.upper(), v)
        self.merge.setCurrentIndex(max(0, self.merge.findData(s.media_merge_format)))
        f.addRow("Merge format:", self.merge)
        self.cookies = QCheckBox("Allow FastFetch to read sign-in cookies from my browser")
        self.cookies.setChecked(s.allow_browser_cookies)
        f.addRow("", self.cookies)
        self.cookie_browser = QComboBox()
        for b in BROWSERS:
            self.cookie_browser.addItem(b.capitalize() or "(choose browser)", b)
        self.cookie_browser.setCurrentIndex(max(0, self.cookie_browser.findData(s.cookies_browser)))
        f.addRow("Browser:", self.cookie_browser)
        note = QLabel("Cookies are used only for content you are authorized to access, are read at download time, "
                      "and are never stored by FastFetch or written to logs.")
        note.setWordWrap(True)
        note.setObjectName("Muted")
        f.addRow("", note)
        tabs.addTab(m, "Media")

        i = QWidget()
        f = QFormLayout(i)
        self.sha = QCheckBox("Compute SHA-256 for every completed download")
        self.sha.setChecked(s.compute_sha256)
        f.addRow("", self.sha)
        self.cleanup = _spin(1, 365, s.temp_cleanup_days, " days")
        f.addRow("Remove partial data of failed/cancelled downloads after:", self.cleanup)
        self.browser = QCheckBox("Accept links from the FastFetch browser extension")
        self.browser.setChecked(s.browser_integration)
        f.addRow("", self.browser)
        tabs.addTab(i, "Integrity & browser")

        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.result_settings: Settings | None = None

    def _accept(self) -> None:
        if self.cookies.isChecked() and not self.original.allow_browser_cookies:
            answer = QMessageBox.question(
                self, "Allow browser cookies?",
                "FastFetch will read your browser's cookies when a media site requires sign-in. Only enable this "
                "for sites where you are authorized to download content. Continue?")
            if answer != QMessageBox.StandardButton.Yes:
                self.cookies.setChecked(False)
                return
        if self.cookies.isChecked() and not self.cookie_browser.currentData():
            QMessageBox.warning(self, "Choose a browser", "Select which browser's cookies may be used.")
            return
        s = copy.deepcopy(self.original)
        s.download_dir = self.download_dir.text().strip() or s.download_dir
        s.use_category_subfolders = self.subfolders.isChecked()
        s.category_folders = {k: e.text().strip() for k, e in self.category_dirs.items() if e.text().strip()}
        s.filename_conflict = self.conflict.currentData()
        s.resume_on_startup = self.resume_startup.isChecked()
        s.theme = self.theme.currentData()
        s.max_connections_per_file = self.max_conn.value()
        s.connections_per_file = self.connections.currentData()
        s.max_connections_per_host = self.per_host.value()
        s.max_simultaneous_downloads = self.simultaneous.value()
        s.retry_attempts = self.retries.value()
        s.auto_retry_failed_downloads = self.auto_retries.value()
        s.dynamic_segmentation = self.dynamic.isChecked()
        s.adaptive_connections = self.adaptive.isChecked()
        s.resume_support = self.resume.isChecked()
        s.min_segment_size = self.min_seg.value() * 1024
        s.global_speed_limit = self.global_limit.value() * 1024
        s.per_download_speed_limit = self.per_limit.value() * 1024
        s.connect_timeout = self.connect_timeout.value()
        s.read_timeout = self.read_timeout.value()
        s.user_agent = self.user_agent.text().strip() or s.user_agent
        s.http_backend = self.backend.currentData()
        s.proxy_url = self.proxy.text().strip()
        s.use_system_proxy = self.system_proxy.isChecked()
        s.verify_tls = self.verify_tls.isChecked()
        s.block_private_redirects = self.block_private.isChecked()
        s.ffmpeg_path = self.ffmpeg.text().strip()
        s.ffprobe_path = self.ffprobe.text().strip()
        s.media_default_quality = self.quality.currentData()
        s.media_merge_format = self.merge.currentData()
        s.allow_browser_cookies = self.cookies.isChecked()
        s.cookies_browser = self.cookie_browser.currentData() or ""
        s.compute_sha256 = self.sha.isChecked()
        s.temp_cleanup_days = self.cleanup.value()
        s.browser_integration = self.browser.isChecked()
        s.validate()
        self.result_settings = s
        self.accept()
