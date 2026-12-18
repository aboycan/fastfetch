"""Media download options: shows only what the extractor reported as available."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QVBoxLayout)

from fastfetch.config.settings import Settings
from fastfetch.gui.download_dialog import StartOptions, folder_picker
from fastfetch.media.formatforge import AUDIO_FORMATS, SHARE, SHARE_LABEL, VIDEO_CONTAINERS
from fastfetch.media.metadata import MediaInfo
from fastfetch.utils.file_utils import sanitize_filename
from fastfetch.utils.speed_calculator import format_eta, format_size


def size_text(size: int | None, estimate: bool) -> str:
    if size is None:
        return "size unknown"
    return ("≈ " if estimate else "") + format_size(size) + (" (estimate)" if estimate else "")


class MediaOptionsDialog(QDialog):
    def __init__(self, analysis, settings: Settings, dest_override: str | None = None, parent=None):
        super().__init__(parent)
        info: MediaInfo = analysis.media
        self.info = info
        self.analysis = analysis
        self.setWindowTitle("Media download options")
        self.setMinimumWidth(680)
        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        self.thumb = QLabel()
        self.thumb.setFixedSize(192, 108)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setText("No thumbnail")
        self.thumb.setObjectName("Card")
        top.addWidget(self.thumb)
        meta = QVBoxLayout()
        title = QLabel(info.title)
        title.setWordWrap(True)
        title.setObjectName("CardValue")
        meta.addWidget(title)
        for line in (f"Source: {info.extractor}" + (f" · {info.uploader}" if info.uploader else ""),
                     f"Duration: {format_eta(info.duration) if info.duration else 'unknown'}",
                     f"Extractor version: {info.extractor_version or 'unknown'}"):
            lab = QLabel(line)
            lab.setObjectName("Muted")
            meta.addWidget(lab)
        meta.addStretch(1)
        top.addLayout(meta, 1)
        lay.addLayout(top)

        form = QFormLayout()
        self.quality = QComboBox()
        for opt in info.quality_options():
            self.quality.addItem(f"{opt.label} — {size_text(opt.est_size, opt.size_is_estimate)}", opt.key)
        default = settings.media_default_quality
        idx = self.quality.findData(default)
        if idx >= 0:
            self.quality.setCurrentIndex(idx)
        form.addRow("Quality:", self.quality)

        self.format = QComboBox()
        self.format.addItem("Automatic (best match for the quality above)", None)
        for f in info.formats:
            self.format.addItem(f"{f.format_id}: {f.label()} — {size_text(f.filesize, f.size_is_estimate)}", f.format_id)
        form.addRow("Specific format:", self.format)

        self.audio_format = QComboBox()
        self.audio_format.addItem("Original audio format", None)
        for a in AUDIO_FORMATS:
            self.audio_format.addItem(a.upper(), a)
        form.addRow("Audio-only format:", self.audio_format)

        self.container = QComboBox()
        for c in ("mp4", "mkv", "webm"):
            self.container.addItem(c.upper(), c)
        self.container.setCurrentText(settings.media_merge_format.upper())
        form.addRow("Merge into:", self.container)

        self.subtitles = QListWidget()
        self.subtitles.setMaximumHeight(90)
        for lang, exts in sorted(info.subtitles.items()):
            item = QListWidgetItem(f"{lang} ({', '.join(e for e in exts if e)})")
            item.setData(Qt.ItemDataRole.UserRole, lang)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.subtitles.addItem(item)
        if not info.subtitles:
            self.subtitles.addItem("No subtitles available")
            self.subtitles.setEnabled(False)
        form.addRow("Subtitles:", self.subtitles)

        self.save_thumb = QCheckBox("Save thumbnail")
        self.save_thumb.setEnabled(bool(info.thumbnail))
        form.addRow("", self.save_thumb)

        self.convert = QComboBox()
        self.convert.addItem("No conversion", None)
        self.convert.addItem(f"Make {SHARE_LABEL}", SHARE)
        for t in (*AUDIO_FORMATS, *VIDEO_CONTAINERS):
            self.convert.addItem(f"Convert a copy to {t.upper()}", t)
        form.addRow("After download:", self.convert)

        self.filename = QLineEdit(sanitize_filename(info.title))
        form.addRow("File name:", self.filename)
        picker, self.dest = folder_picker(dest_override or str(settings.folder_for_category(analysis.category)), self)
        form.addRow("Save to:", picker)
        self.start = StartOptions()
        form.addRow("When:", self.start)
        lay.addLayout(form)

        for w in info.warnings:
            note = QLabel(f"⚠ {w}")
            note.setWordWrap(True)
            note.setObjectName("Muted")
            lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Download")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self.quality.currentIndexChanged.connect(self._sync)
        self.format.currentIndexChanged.connect(self._sync)
        self._sync()
        self._net = None
        if info.thumbnail and info.thumbnail.startswith("https://"):
            self._net = QNetworkAccessManager(self)
            self._net.finished.connect(self._thumb_loaded)
            self._net.get(QNetworkRequest(QUrl(info.thumbnail)))

    def _sync(self) -> None:
        audio = self.quality.currentData() == "audio"
        manual = self.format.currentData() is not None
        self.audio_format.setEnabled(audio and not manual)
        self.container.setEnabled(not audio)
        self.quality.setEnabled(not manual)

    def _thumb_loaded(self, reply: QNetworkReply) -> None:
        if reply.error() == QNetworkReply.NetworkError.NoError:
            pix = QPixmap()
            if pix.loadFromData(reply.readAll()):
                self.thumb.setPixmap(pix.scaled(self.thumb.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))
        reply.deleteLater()

    def values(self) -> dict:
        quality = self.quality.currentData() or "best"
        subs = [self.subtitles.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.subtitles.count())
                if self.subtitles.item(i).checkState() == Qt.CheckState.Checked]
        opts = {"quality": quality, "format_id": self.format.currentData(), "audio_only": quality == "audio",
                "audio_format": self.audio_format.currentData() if quality == "audio" else None,
                "container": self.container.currentData(), "subtitles": subs,
                "thumbnail": self.save_thumb.isChecked(), "convert_to": self.convert.currentData()}
        opts = {k: v for k, v in opts.items() if v not in (None, [], False)}
        v = {"engine": "mediacore", "media_options": opts, "filename": self.filename.text().strip() or None,
             "dest_dir": self.dest.text().strip() or None,
             "media_info": {"title": self.info.title, "extractor": self.info.extractor,
                            "uploader": self.info.uploader, "duration": self.info.duration}}
        v.update(self.start.values())
        return v
