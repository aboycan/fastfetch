"""Custom painted widgets: metric card, live speed graph, segment map."""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

from fastfetch.gui.theme import palette
from fastfetch.utils.speed_calculator import format_speed


class MetricCard(QFrame):
    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        self.value = QLabel("–")
        self.value.setObjectName("CardValue")
        cap = QLabel(label)
        cap.setObjectName("CardLabel")
        lay.addWidget(self.value)
        lay.addWidget(cap)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, text: str) -> None:
        self.value.setText(text)


class SpeedGraph(QWidget):
    """Rolling aggregate-speed graph (last `capacity` samples)."""

    def __init__(self, capacity: int = 120, theme: str = "dark", parent=None):
        super().__init__(parent)
        self.samples: deque[float] = deque([0.0] * capacity, maxlen=capacity)
        self.theme = theme
        self.setMinimumHeight(90)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def push(self, value: float) -> None:
        self.samples.append(max(0.0, value))
        self.update()

    def paintEvent(self, _event) -> None:
        p = palette(self.theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QPen(QColor(p["border"]), 1))
        painter.setBrush(QBrush(QColor(p["surface"])))
        painter.drawRoundedRect(rect, 8, 8)
        peak = max(max(self.samples), 1.0)
        n = len(self.samples)
        inner = rect.adjusted(10, 24, -10, -8)
        path = QPainterPath()
        for i, v in enumerate(self.samples):
            x = inner.left() + inner.width() * i / max(1, n - 1)
            y = inner.bottom() - inner.height() * (v / peak)
            if i == 0:
                path.moveTo(QPointF(x, y))
            else:
                path.lineTo(QPointF(x, y))
        fill = QPainterPath(path)
        fill.lineTo(QPointF(inner.right(), inner.bottom()))
        fill.lineTo(QPointF(inner.left(), inner.bottom()))
        fill.closeSubpath()
        accent = QColor(p["accent"])
        shade = QColor(accent)
        shade.setAlpha(50)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shade)
        painter.drawPath(fill)
        painter.setPen(QPen(accent, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.setPen(QColor(p["muted"]))
        painter.drawText(rect.adjusted(10, 4, -10, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                         f"Speed  {format_speed(self.samples[-1])}")
        painter.drawText(rect.adjusted(10, 4, -10, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                         f"peak {format_speed(peak)}")
        painter.end()


class SegmentBar(QWidget):
    """Live connection visualisation: one coloured span per byte-range segment."""

    def __init__(self, theme: str = "dark", parent=None):
        super().__init__(parent)
        self.theme = theme
        self.total = 0
        self.segments: list[tuple[int, int, int, str]] = []
        self.setMinimumHeight(28)

    def set_segments(self, total: int | None, segments) -> None:
        self.total = total or 0
        self.segments = list(segments or [])
        self.update()

    def paintEvent(self, _event) -> None:
        p = palette(self.theme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 4, -1, -4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p["track"]))
        painter.drawRoundedRect(rect, 4, 4)
        if self.total > 0:
            done_c, active_c = QColor(p["accent"]), QColor(p["success"])
            for start, end, downloaded, state in self.segments:
                x = rect.left() + rect.width() * start / self.total
                w = rect.width() * min(downloaded, end - start + 1) / self.total
                painter.setBrush(active_c if state == "active" else done_c)
                painter.drawRect(QRectF(x, rect.top(), max(w, 0.0), rect.height()))
                painter.setPen(QPen(QColor(p["bg"]), 1))
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                painter.setPen(Qt.PenStyle.NoPen)
        painter.end()
