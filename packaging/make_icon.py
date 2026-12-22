"""Regenerate assets/shini.ico from assets/logo.svg.

Large sizes render the full logo (bars + gear) from the SVG. Small sizes
(<= 48 px) use a simplified mark (background + three bars): the gear turns
into an unreadable blob at taskbar/tray sizes.

Usage: python packaging/make_icon.py
"""

import os
import struct
import sys

from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtSvg import QSvgRenderer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVG_PATH = os.path.join(ROOT, "assets", "logo.svg")
ICO_PATH = os.path.join(ROOT, "assets", "shini.ico")

SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
SMALL_MAX = 48

BG_TOP = QtGui.QColor("#0f111a")
BG_BOTTOM = QtGui.QColor("#1a1d2e")
BAR_START = QtGui.QColor("#5ab3ff")
BAR_END = QtGui.QColor("#a85cf5")


def render_full(renderer, size):
    img = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32)
    img.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    renderer.render(p)
    p.end()
    return img


def render_small(size):
    img = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32)
    img.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

    s = float(size)
    bg = QtGui.QLinearGradient(0, 0, s, s)
    bg.setColorAt(0.0, BG_TOP)
    bg.setColorAt(1.0, BG_BOTTOM)
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QBrush(bg))
    p.drawRoundedRect(QtCore.QRectF(0, 0, s, s), s * 0.13, s * 0.13)

    bars = [(0.20, 0.22, 0.60), (0.20, 0.42, 0.47), (0.20, 0.62, 0.33)]
    bar_h = max(1.0, s * 0.10)
    grad = QtGui.QLinearGradient(s * 0.2, 0, s * 0.8, 0)
    grad.setColorAt(0.0, BAR_START)
    grad.setColorAt(1.0, BAR_END)
    p.setBrush(QtGui.QBrush(grad))
    for x, y, w in bars:
        p.drawRoundedRect(
            QtCore.QRectF(s * x, s * y, s * w, bar_h),
            bar_h * 0.3, bar_h * 0.3,
        )
    p.end()
    return img


def png_bytes(img):
    buf = QtCore.QBuffer()
    buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def main():
    app = QtWidgets.QApplication(sys.argv)  # noqa: F841 (needed for QImage/QPainter)
    renderer = QSvgRenderer(SVG_PATH)
    if not renderer.isValid():
        raise SystemExit(f"invalid SVG: {SVG_PATH}")

    entries = []
    for size in SIZES:
        img = render_small(size) if size <= SMALL_MAX else render_full(renderer, size)
        entries.append((size, png_bytes(img)))

    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    directory = b""
    payload = b""
    for size, data in entries:
        directory += struct.pack(
            "<BBBBHHII",
            size if size < 256 else 0,
            size if size < 256 else 0,
            0, 0, 1, 32, len(data), offset,
        )
        payload += data
        offset += len(data)

    with open(ICO_PATH, "wb") as f:
        f.write(header + directory + payload)
    print(f"Wrote {ICO_PATH} ({os.path.getsize(ICO_PATH)} bytes, {len(entries)} sizes)")


if __name__ == "__main__":
    main()
