"""Takes screenshots of the Remote Typer window (light and dark) for the README.

python make_screenshots.py docs/screenshot-windows.png

Uses sample code and a stand-in keyboard backend, so nothing is typed or pasted.
"""
import os
import sys
import tempfile

# Keep the screenshot independent of any saved settings on this computer.
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp())

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication

QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, tempfile.mkdtemp())

import remote_typer_app as rt

SAMPLE = """/* Example: build a cohort and summarize it */
libname proj "/data/project";

data work.cohort;
  set proj.patients;
  where age >= 66 and index_date >= '01JAN2020'd;
run;

proc means data=work.cohort n mean std min max;
  class sex;
  var age;
run;

proc freq data=work.cohort;
  tables region * outcome / chisq;
run;
"""


class StandIn:
    """Answers the app's questions without touching the real keyboard or clipboard."""
    platform = "screenshot"

    def trusted(self, prompt=False):
        return True

    def frontmost(self):
        return None, ""

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def main(out_path):
    """Saves a light screenshot at out_path and a dark one next to it (name-dark.png)."""
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(rt.APP_NAME)
    accent = rt.system_accent(app)
    app.setStyle("Fusion")
    theme = rt.ThemeManager(app, accent)
    root, ext = os.path.splitext(out_path)
    shots = [("light", out_path), ("dark", f"{root}-dark{ext or '.png'}")]
    QSettings(rt.ORG, "RemoteTyper").setValue("appearance", "light")
    win = rt.MainWindow(StandIn(), theme)
    win.editor.setPlainText(SAMPLE)
    example = r"C:\Users\me\Documents\example.sas" if rt.IS_WIN else "~/Documents/example.sas"
    win.path_edit.setText(example)
    win.loaded_path = example
    win._set_source("file", "example.sas")
    win.update_stats()
    win.set_status("Load or paste your code, then press Start.")
    # Render at full size whatever the size of the screen on the build machine.
    win.setAttribute(Qt.WA_DontShowOnScreen, True)
    size = win.default_size(fit_screen=False)  # the size the app opens at on a large screen
    win.resize(size)
    win.show()
    results = []

    def shoot():
        scheme, path = shots[len(results)]
        theme.set_mode(scheme)
        win.resize(size)
        app.processEvents()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        ok = win.grab().save(path)
        print("saved" if ok else "FAILED to save", path, f"({scheme})")
        results.append(ok)
        if len(results) < len(shots):
            QTimer.singleShot(800, shoot)
        else:
            app.exit(0 if all(results) else 1)

    QTimer.singleShot(1500, shoot)
    return app.exec()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
