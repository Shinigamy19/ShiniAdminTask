"""Live sparkline charts drawn with QPainter - no external dependencies."""

from __future__ import annotations

from collections import deque

from PyQt6 import QtCore, QtGui, QtWidgets


class SparkChart(QtWidgets.QWidget):
    """A live line chart with area fill, current value and min/max/avg stats."""

    def __init__(self, title: str, unit: str = "%", color: str = "#89b4fa",
                 max_points: int = 120, max_value: float = 100.0, parent=None):
        super().__init__(parent)
        self.title = title
        self.unit = unit
        self.color = QtGui.QColor(color)
        self.max_points = max_points
        self.fixed_max = max_value
        self._values = deque(maxlen=max_points)
        self.setMinimumHeight(140)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Expanding)

    def add_value(self, value: float):
        self._values.append(float(value))
        self.update()

    def values(self):
        return list(self._values)

    def _scale_max(self) -> float:
        if not self._values:
            return self.fixed_max
        peak = max(self._values)
        if self.fixed_max and peak <= self.fixed_max:
            return self.fixed_max
        # round up to a nice number
        for cap in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000):
            if peak <= cap:
                return float(cap)
        return peak * 1.2

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)

        # Card background
        bg = QtGui.QColor("#1e1e2e")
        border = QtGui.QColor("#313244")
        painter.setPen(QtGui.QPen(border, 1))
        painter.setBrush(bg)
        painter.drawRoundedRect(rect, 8, 8)

        margin = 12
        title_rect = QtCore.QRect(rect.left() + margin, rect.top() + 8, rect.width() - 2 * margin, 18)
        painter.setPen(QtGui.QColor("#a6adc8"))
        f = painter.font()
        f.setPointSizeF(9.5)
        f.setBold(True)
        painter.setFont(f)
        painter.drawText(title_rect, QtCore.Qt.AlignmentFlag.AlignLeft, self.title)

        # Current value
        current = self._values[-1] if self._values else 0.0
        f.setPointSizeF(18)
        painter.setFont(f)
        painter.setPen(self.color)
        val_rect = QtCore.QRect(rect.left() + margin, rect.top() + 26, rect.width() - 2 * margin, 26)
        painter.drawText(val_rect, QtCore.Qt.AlignmentFlag.AlignLeft,
                         f"{current:.1f} {self.unit}")

        # Stats
        if self._values:
            mn, mx = min(self._values), max(self._values)
            avg = sum(self._values) / len(self._values)
            f.setPointSizeF(8.5)
            f.setBold(False)
            painter.setFont(f)
            painter.setPen(QtGui.QColor("#6c7086"))
            stats_rect = QtCore.QRect(rect.left() + margin, rect.top() + 52, rect.width() - 2 * margin, 16)
            painter.drawText(stats_rect, QtCore.Qt.AlignmentFlag.AlignLeft,
                             f"min {mn:.1f}   max {mx:.1f}   avg {avg:.1f}")

        # Plot area
        plot = QtCore.QRect(rect.left() + margin, rect.top() + 72,
                            rect.width() - 2 * margin, rect.height() - 72 - margin)
        if plot.height() <= 4 or plot.width() <= 4:
            painter.end()
            return

        # Grid lines
        painter.setPen(QtGui.QPen(QtGui.QColor("#313244"), 1, QtCore.Qt.PenStyle.DotLine))
        for i in range(1, 4):
            y = plot.top() + plot.height() * i / 4
            painter.drawLine(plot.left(), int(y), plot.right(), int(y))

        scale_max = self._scale_max() or 1.0
        n = len(self._values)
        if n < 2:
            painter.end()
            return

        step_x = plot.width() / (self.max_points - 1)
        points = []
        start_offset = self.max_points - n
        for i, v in enumerate(self._values):
            x = plot.left() + (start_offset + i) * step_x
            y = plot.bottom() - (v / scale_max) * plot.height()
            points.append(QtCore.QPointF(x, y))

        # Area fill
        area = QtGui.QPainterPath()
        area.moveTo(points[0].x(), plot.bottom())
        for pt in points:
            area.lineTo(pt)
        area.lineTo(points[-1].x(), plot.bottom())
        area.closeSubpath()

        grad = QtGui.QLinearGradient(0, plot.top(), 0, plot.bottom())
        c = QtGui.QColor(self.color)
        c.setAlpha(90)
        grad.setColorAt(0.0, c)
        c2 = QtGui.QColor(self.color)
        c2.setAlpha(10)
        grad.setColorAt(1.0, c2)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QBrush(grad))
        painter.drawPath(area)

        # Line
        pen = QtGui.QPen(self.color, 2)
        pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        path = QtGui.QPainterPath(points[0])
        for pt in points[1:]:
            path.lineTo(pt)
        painter.drawPath(path)

        # Last point dot
        painter.setBrush(self.color)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.drawEllipse(points[-1], 3, 3)

        painter.end()
