"""Takes a screenshot of the Remote Typer window for the README.

python make_screenshots.py docs/screenshot-windows.png

Uses sample code and a stand-in keyboard backend, so nothing is typed or pasted.
"""
import os
import sys
import tempfile

# Keep the screenshot independent of any saved settings on this computer.
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp())

from PySide6.QtCore import QSettings, QTimer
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
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(rt.APP_NAME)
    app.setStyle("Fusion")
    arrows = rt.arrow_images()
    app.setStyleSheet(rt.STYLE.replace("@UP@", arrows["up"]).replace("@DOWN@", arrows["down"]))
    win = rt.MainWindow(StandIn())
    win.editor.setPlainText(SAMPLE)
    example = r"C:\Users\me\Documents\example.sas" if rt.IS_WIN else "~/Documents/example.sas"
    win.path_edit.setText(example)
    win.file_label.setText("📄 example.sas")
    win.set_status("Load or paste your code, then press Start.")
    win.resize(1020, 840)
    win.show()

    def shoot():
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        # Render the window's content at full size, whatever the screen size.
        content = win.content
        content.setMinimumSize(1020, 840)
        content.resize(1020, 840)
        content.layout().activate()
        ok = content.grab().save(out_path)
        print("saved" if ok else "FAILED to save", out_path)
        app.exit(0 if ok else 1)

    QTimer.singleShot(1500, shoot)
    return app.exec()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
