import sys
import os
import time

t_start = time.time()
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PyQt6 import QtWidgets
app = QtWidgets.QApplication(sys.argv)
t_qt = time.time()

from ui.main_window import MainWindow
t_import = time.time()

win = MainWindow()
win.show()
t_init = time.time()

# Stop background timers so we measure exactly one refresh cycle
win.timer.stop()
win.hist_timer.stop()
win.tray_timer.stop()
win.watchdog.stop()

print(f'Qt app:      {t_qt - t_start:.2f}s')
print(f'imports UI:  {t_import - t_qt:.2f}s')
print(f'MainWindow:  {t_init - t_import:.2f}s')
print(f'TOTAL start: {t_init - t_start:.2f}s')
print()

# One full refresh cycle with cold caches
win._proc_label_cache.clear()
import core.rust_processes as rp
rp._LAST_HW_TS = 0
rp._LAST_HW = None

t0 = time.time()
win.refresh()
while win._worker is not None and win._worker.isRunning():
    QtWidgets.QApplication.processEvents()
    time.sleep(0.01)
# let the finished signal arrive
for _ in range(20):
    QtWidgets.QApplication.processEvents()
    time.sleep(0.01)
t1 = time.time()
print(f'First full refresh (cold caches): {t1-t0:.2f}s')

t0 = time.time()
win.refresh()
while win._worker is not None and win._worker.isRunning():
    QtWidgets.QApplication.processEvents()
    time.sleep(0.01)
for _ in range(20):
    QtWidgets.QApplication.processEvents()
    time.sleep(0.01)
t1 = time.time()
print(f'Second refresh (warm): {t1-t0:.2f}s')

# Tab switches (each first refresh)
for idx, name in [(1, 'Rendimiento'), (2, 'Servicios'), (3, 'Inicio'), (4, 'Conexiones'), (5, 'Historial'), (6, 'Hardware'), (8, 'Arbol'), (9, 'Alertas')]:
    t0 = time.time()
    win.tabs.setCurrentIndex(idx)
    QtWidgets.QApplication.processEvents()
    t1 = time.time()
    print(f'Tab "{name}": {t1-t0:.2f}s')