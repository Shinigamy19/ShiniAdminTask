"""Live sparkline charts drawn with QPainter - no external dependencies."""

from __future__ import annotations

from collections import deque

from PyQt6 import QtCore, QtGui, QtWidgets


class SparkChart(QtWidgets.QWidget):
    """A live line chart with area fill, current value and min/max/avg stats."""

    def __init__(self, title: str, unit: str = "%", color: str = "#89b4fa",
                 max_points: int = 120, max_value: float = 100.0, parent=None,
                 secondary_color: str = "", primary_label: str = "",
                 secondary_label: str = ""):
        super().__init__(parent)
        self.title = title
        self.unit = unit
        self.color = QtGui.QColor(color)
        self.secondary_color = QtGui.QColor(secondary_color) if secondary_color else None
        self.primary_label = primary_label
        self.secondary_label = secondary_label
        self.max_points = max_points
        self.fixed_max = max_value
        self._values = deque(maxlen=max_points)
        self._values2 = deque(maxlen=max_points)
        self.setMinimumHeight(140)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Expanding)

    def add_value(self, value: float, second: float = None):
        self._values.append(float(value))
        if second is not None:
            while len(self._values2) < len(self._values) - 1:
                self._values2.append(0.0)
            self._values2.append(float(second))
        self.update()

    def values(self):
        return list(self._values)

    def _scale_max(self) -> float:
        peak = max(self._values) if self._values else 0.0
        if self._values2:
            peak = max(peak, max(self._values2))
        if not self._values and not self._values2:
            return self.fixed_max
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

        # Legend (series names) on the title row, right aligned
        if self.primary_label or self.secondary_label:
            f.setPointSizeF(8.5)
            f.setBold(False)
            painter.setFont(f)
            lx = rect.right() - margin
            for label, color in (
                (self.secondary_label, self.secondary_color),
                (self.primary_label, self.color),
            ):
                if not label:
                    continue
                fm = painter.fontMetrics()
                tw = fm.horizontalAdvance(label)
                lx -= tw
                painter.setPen(QtGui.QColor("#a6adc8"))
                painter.drawText(QtCore.QRect(lx, rect.top() + 8, tw, 16),
                                 QtCore.Qt.AlignmentFlag.AlignRight, label)
                lx -= 10
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(QtCore.QPointF(lx, rect.top() + 16), 4, 4)
                lx -= 18
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)

        scale_max = self._scale_max() or 1.0
        n = max(len(self._values), len(self._values2))
        if n < 2:
            painter.end()
            return

        # Span the full plot width with the samples we have: using max_points
        # here squeezed a short series into the last few pixels at the right.
        step_x = plot.width() / (n - 1)

        def series_points(values):
            pts = []
            for i, v in enumerate(values):
                x = plot.left() + i * step_x
                y = plot.bottom() - (min(v, scale_max) / scale_max) * plot.height()
                pts.append(QtCore.QPointF(x, y))
            return pts

        def draw_series(points, color, fill):
            if len(points) < 2:
                return
            if fill:
                area = QtGui.QPainterPath()
                area.moveTo(points[0].x(), plot.bottom())
                for pt in points:
                    area.lineTo(pt)
                area.lineTo(points[-1].x(), plot.bottom())
                area.closeSubpath()
                grad = QtGui.QLinearGradient(0, plot.top(), 0, plot.bottom())
                c = QtGui.QColor(color)
                c.setAlpha(70)
                grad.setColorAt(0.0, c)
                c2 = QtGui.QColor(color)
                c2.setAlpha(8)
                grad.setColorAt(1.0, c2)
                painter.setPen(QtCore.Qt.PenStyle.NoPen)
                painter.setBrush(QtGui.QBrush(grad))
                painter.drawPath(area)
            pen = QtGui.QPen(color, 2)
            pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            path = QtGui.QPainterPath(points[0])
            for pt in points[1:]:
                path.lineTo(pt)
            painter.drawPath(path)
            painter.setBrush(color)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.drawEllipse(points[-1], 3, 3)

        if self._values2 and self.secondary_color:
            draw_series(series_points(self._values2), self.secondary_color, False)
        draw_series(series_points(self._values), self.color, True)

        # Scale and window captions
        f.setPointSizeF(7.5)
        f.setBold(False)
        painter.setFont(f)
        painter.setPen(QtGui.QColor("#585b70"))
        painter.drawText(QtCore.QRect(plot.left() + 2, plot.top(), 60, 12),
                         QtCore.Qt.AlignmentFlag.AlignLeft,
                         f"{scale_max:g} {self.unit}")
        painter.drawText(QtCore.QRect(plot.right() - 62, plot.bottom() - 14, 60, 12),
                         QtCore.Qt.AlignmentFlag.AlignRight,
                         f"{self.max_points} s")

        painter.end()
