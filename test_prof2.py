import sys
import os
import time
import cProfile
import pstats
import io

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PyQt6 import QtWidgets
app = QtWidgets.QApplication(sys.argv)
from ui.main_window import MainWindow

win = MainWindow()
win.show()
win.refresh()
for _ in range(50):
    QtWidgets.QApplication.processEvents()
    time.sleep(0.01)

pr = cProfile.Profile()
pr.enable()

# Run the real event loop for 12 seconds
t0 = time.time()
while time.time() - t0 < 12:
    QtWidgets.QApplication.processEvents()
    time.sleep(0.005)

pr.disable()
s = io.StringIO()
ps = pstats.Stats(pr, stream=s).sort_stats('cumulative')
ps.print_stats(40)
out = s.getvalue()
# Filter: drop pure Qt/threading internals
for line in out.splitlines():
    if 'PyQt6' in line or 'sip' in line:
        continue
    print(line)