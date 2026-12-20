"""SAS typing test for Remote Typer.

A small, separate test app. It types one fixed SAS test program into an empty SAS program
window, in one of four numbered modes, so that someone with access to SAS can find out which
way of typing gives exact code there. The modes are numbered on purpose: the tester only reports
the number of the mode that worked.

Like Remote Typer it only sends keystrokes to the window in front. It does not read the screen,
the clipboard or any file.

It uses the keyboard code of remote_typer_app.py, so it must sit next to that file.
"""

import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

import remote_typer_app as rt

TOOL_NAME = "Remote Typer SAS test"
TOOL_VERSION = "1"

# How each mode types. Only the numbers are shown in the window.
#   1 plain:      every line as it is (Remote Typer 2.2.1, default settings)
#   2 strip:      leading spaces removed (2.2.1 option "Remove indentation")
#   3 shift_home: Shift+Home after each Enter, then the line with its spaces (2.3 option)
#   4 home_end:   Home after each Enter, the line with its spaces, End before the next Enter
#   5 relative:   no Home key. Expects the editor to repeat the previous line's spaces after
#                 Enter, and types only the difference (extra spaces, or Backspace for fewer)
MODES = {1: "plain", 2: "strip", 3: "shift_home", 4: "home_end", 5: "relative"}

# Seconds: (between keys, extra after Enter, after Home / End / Shift+Home, key hold)
SPEEDS = {
    "Normal": (0.025, 0.25, 0.08, 0.01),
    "Slow (for a slow connection)": (0.05, 0.5, 0.15, 0.015),
}
SELFTEST_SPEED = (0.004, 0.03, 0.03, 0.004)
COUNTDOWN_S = 5

# Lines the SAS program checks by itself (no semicolons allowed in them).
DATA_LINES = [
    "if a then do",
    "    x = 1",
    "    if b then do",
    "        y = 2",
    "            deep = 3",
    "    end",
    "    z = 4",
    "end",
    "  two spaces",
    "      six spaces",
    "   three spaces",
    "back to zero",
]

PROGRAM = """\
/* Remote Typer SAS test, mode {m}. Uses only SASHELP.CLASS. */
data work.rt_class;
    set sashelp.class;
    length group $8;
    if age >= 13 then do;
        group = "teen";
        if sex = 'F' then do;
            ratio = round(weight / height, 0.01);
        end;
        else ratio = .;
    end;
    else group = 'child';
run;

proc means data=work.rt_class noprint;
    class group;
    var height weight;
    output out=work.rt_means mean=;
run;

%macro rt_loop(n=2);
    %do i = 1 %to &n;
        %put NOTE: RTTEST loop &i of &n;
    %end;
%mend rt_loop;
%rt_loop(n=2)

proc datasets library=work nolist;
    delete rt_class rt_means;
quit;

* The step below checks the lines after DATALINES and writes RTTEST lines to the log;
data _null_;
    infile datalines truncover end=last;
    input line $char72.;
    n + 1;
    exp_ind = input(scan("{ind}", n, " "), 8.);
    exp_txt = scan("{txt}", n, "|");
    ind = verify(line, " ") - 1;
    if ind ne exp_ind or strip(line) ne exp_txt then do;
        bad + 1;
        put "RTTEST line " n "has " ind "spaces, expected " exp_ind;
        put "RTTEST   it reads: " line $char72.;
    end;
    if index(line, "09"x) then put "RTTEST line " n "contains a Tab";
    if last then do;
        if bad = 0 and n = {count} then
            put "RTTEST mode {m}: MATCH, indentation and text exact";
        else put "RTTEST mode {m}: DIFFERENT, " bad "of " n "lines wrong";
    end;
datalines;
{data}
;
run;"""


def program_for(mode):
    """The SAS program as it should look in SAS after typing in this mode."""
    return PROGRAM.format(
        m=mode,
        ind=" ".join(str(len(s) - len(s.lstrip(" "))) for s in DATA_LINES),
        txt="|".join(s.strip() for s in DATA_LINES),
        count=len(DATA_LINES),
        data="\n".join(DATA_LINES),
    )


def expected_text(mode):
    """What a plain text box (no auto-indent) should hold after typing in this mode."""
    text = program_for(mode)
    if MODES[mode] == "strip":
        return "\n".join(line.lstrip(" ") for line in text.split("\n"))
    if MODES[mode] == "relative":
        # No auto-indent: each line gets only its extra spaces, and Backspaces eat into the
        # end of the line before.
        out = []
        for k, v in actions_for(mode):
            if k == "char":
                out.append(v)
            elif k == "enter":
                out.append("\n")
            elif v == "backspace" and out:
                out.pop()
        return "".join(out)
    return text


def lead(line):
    """Number of leading spaces; an empty line counts as 0."""
    return len(line) - len(line.lstrip(" "))


def actions_for(mode):
    """The keys of one run: ("char", c), ("key", name) or ("enter", None)."""
    how = MODES[mode]
    lines = program_for(mode).split("\n")
    out = []
    for i, line in enumerate(lines):
        if i > 0:
            out.append(("enter", None))
            if how == "shift_home":
                out.append(("key", "shift_home"))
            elif how == "home_end":
                out.append(("key", "home"))
        if how == "strip":
            line = line.lstrip(" ")
        elif how == "relative" and i > 0:
            prev = lead(lines[i - 1])
            cur = lead(line)
            if cur < prev:
                out.extend(("key", "backspace") for _ in range(prev - cur))
            line = line[min(cur, prev):]
        out.extend(("char", c) for c in line)
        if how == "home_end" and i < len(lines) - 1:
            out.append(("key", "end"))
    return out


def press(b, name, hold):
    """Home, End, Shift+Home or Backspace, sent the way remote_typer_app.py sends them."""
    if name == "backspace":
        if b.platform == "mac":
            b.tap(rt.KC_BACKSPACE, [], hold)
        else:
            b.tap_scan(rt.SC_BACKSPACE, [], hold)
        return
    if b.platform == "mac":
        if name == "shift_home":
            b.select_line_start(hold)
        else:
            b.tap(rt.KC_HOME if name == "home" else rt.KC_END, [], hold, rt.FLAG_FN)
    else:
        if name == "shift_home":
            b.select_line_start(hold)
        else:
            b.tap_scan(rt.SC_HOME if name == "home" else rt.SC_END, [], hold, ext=True)


class TypeRun:
    """Sends the actions one at a time from a timer, with the safety checks of Remote Typer."""

    def __init__(self, backend, actions, speed, on_progress, on_done, target=None):
        self.b, self.actions, self.speed = backend, actions, speed
        self.on_progress, self.on_done = on_progress, on_done
        self.target = target   # stop if another window comes to the front (None: no check)
        self.i = 0
        self.running = False
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._step)

    def start(self):
        self.running = True
        self.timer.start(0)

    def stop(self, msg="Stopped."):
        if self.running:
            self._finish(False, msg)

    def _finish(self, ok, msg):
        self.running = False
        self.timer.stop()
        try:
            self.b.release_modifiers()
        except Exception:
            pass
        self.on_done(ok, msg)

    def _step(self):
        if not self.running:
            return
        key_gap, enter_gap, special_gap, hold = self.speed
        try:
            if self.b.esc_down():
                return self._finish(False, "Stopped (Esc pressed).")
            if self.b.mouse_in_corner():
                return self._finish(False, "Stopped (pointer in the top-left corner).")
            held = self.b.held_modifier()
            if held:
                return self._finish(False, f"Stopped: the {held} key was held down.")
            if self.target is not None and self.b.frontmost()[0] != self.target:
                return self._finish(False, "Stopped: another window came to the front.")
            kind, value = self.actions[self.i]
            if kind == "char":
                self.b.type_char(value, hold)
                gap = key_gap
            elif kind == "enter":
                self.b.type_char("\n", hold)
                gap = key_gap + enter_gap
            else:
                press(self.b, value, hold)
                gap = special_gap
            self.i += 1
            if self.i % 10 == 0 or self.i == len(self.actions):
                self.on_progress(self.i, len(self.actions))
            if self.i >= len(self.actions):
                return self._finish(True, "Finished.")
            self.timer.start(max(1, int(gap * 1000)))
        except Exception as exc:
            self._finish(False, f"{type(exc).__name__}: {exc}")


def mono_font():
    f = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    f.setPointSize(11)
    return f


class Window(QWidget):
    def __init__(self, backend):
        super().__init__()
        self.b = backend
        self.run = None
        self.count = 0
        self.setWindowTitle(f"{TOOL_NAME} {TOOL_VERSION}")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        lay = QVBoxLayout(self)

        steps = QLabel(
            "<b>How to test</b><ol>"
            "<li>In SAS, open a new, empty program window.</li>"
            "<li>Choose a mode below and click <b>Start</b>.</li>"
            f"<li>Within {COUNTDOWN_S} seconds, click inside the empty SAS window.</li>"
            "<li>Do not touch the keyboard or mouse until it says Finished. "
            "Press <b>Esc</b> to stop.</li>"
            "<li>Run the program in SAS and look for the last line in the log "
            "that starts with <b>RTTEST mode</b>.</li>"
            "<li>Write down the mode, that RTTEST line, and any ERROR in the log. "
            "Close the program window without saving, and test the next mode "
            "in a new, empty window.</li></ol>")
        steps.setWordWrap(True)
        lay.addWidget(steps)

        row = QHBoxLayout()
        row.addWidget(QLabel("Mode"))
        self.mode = QComboBox()
        for m in MODES:
            self.mode.addItem(f"Mode {m}", m)
        row.addWidget(self.mode)
        row.addSpacing(16)
        row.addWidget(QLabel("Speed"))
        self.speed = QComboBox()
        self.speed.addItems(list(SPEEDS))
        row.addWidget(self.speed)
        row.addStretch(1)
        lay.addLayout(row)

        row = QHBoxLayout()
        self.start_btn = QPushButton("Start")
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self.start)
        row.addWidget(self.start_btn)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(lambda: self.cancel("Stopped."))
        row.addWidget(self.stop_btn)
        show = QPushButton("Show the expected program")
        show.clicked.connect(self.show_expected)
        row.addWidget(show)
        row.addStretch(1)
        lay.addLayout(row)

        self.bar = QProgressBar()
        self.bar.setValue(0)
        lay.addWidget(self.bar)
        self.status = QLabel("Ready.")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        note = QLabel("This test app only sends keystrokes. It does not read the screen or any file.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        lay.addWidget(note)
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._countdown)
        self.resize(560, 420)

    def show_expected(self):
        m = self.mode.currentData()
        d = QDialog(self)
        d.setWindowTitle(f"Expected program, mode {m}")
        v = QVBoxLayout(d)
        v.addWidget(QLabel("After typing, the SAS window should hold exactly this:"))
        box = QPlainTextEdit(program_for(m))
        box.setReadOnly(True)
        box.setFont(mono_font())
        box.setLineWrapMode(QPlainTextEdit.NoWrap)
        v.addWidget(box)
        d.resize(640, 640)
        d.exec()

    def _busy(self, busy):
        self.start_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy)
        self.mode.setEnabled(not busy)
        self.speed.setEnabled(not busy)

    def start(self):
        if self.b.platform == "mac" and not self.b.trusted(prompt=True):
            QMessageBox.information(
                self, TOOL_NAME,
                "macOS must allow this app to type. Open System Settings, Privacy & Security, "
                "Accessibility, turn this app on, then quit and open it again.")
            return
        self._busy(True)
        self.bar.setValue(0)
        self.count = COUNTDOWN_S
        self._countdown()
        self.tick.start(1000)

    def _countdown(self):
        if self.count > 0:
            self.status.setText(f"Click inside the empty SAS window now. Typing starts in {self.count}...")
            self.count -= 1
            return
        self.tick.stop()
        key, title = self.b.frontmost()
        if key is None or self.b.is_own(key):
            self.cancel("Not started: click inside the SAS window during the countdown.")
            return
        if hasattr(self.b, "hkl"):
            self.b.set_target(key)  # Windows: use the keyboard layout of that window
        m = self.mode.currentData()
        self.status.setText(f"Typing mode {m} into: {title}")
        self.run = TypeRun(self.b, actions_for(m), SPEEDS[self.speed.currentText()],
                           self._progress, self._done, target=key)
        self.run.start()

    def _progress(self, i, n):
        self.bar.setValue(int(100 * i / n))

    def _done(self, ok, msg):
        self._busy(False)
        m = self.mode.currentData()
        if ok:
            self.status.setText(f"Mode {m}: finished. Now run the program in SAS and read the "
                                "RTTEST line in the log.")
        else:
            self.status.setText(f"Mode {m}: {msg} Close that SAS window without saving and "
                                "start again in a new, empty one.")
        self.b.beep()

    def cancel(self, msg):
        self.tick.stop()
        if self.run and self.run.running:
            self.run.stop(msg)
        else:
            self._busy(False)
            self.status.setText(msg)


def run_selftest(app, backend, out_path):
    """Types every mode into a plain text box of this app and writes what came out.

    In a plain text box there is no auto-indent, so modes 1, 3 and 4 should give the program
    exactly and mode 2 the program without indentation. On a Mac, Home and Shift+Home go to the
    start of the whole text in such a box, so modes 3 and 4 are only reported there.
    """
    lines = [f"{TOOL_NAME} {TOOL_VERSION} self-test on {backend.platform}"]
    box = QPlainTextEdit()
    box.setWindowTitle("self-test")
    box.resize(600, 400)
    box.show()
    must_match = (1, 2, 3, 4, 5) if backend.platform == "windows" else (1, 2, 5)
    # Mode 5 relies on the editor's auto-indent, which a plain box does not have: it is only
    # checked against its own expected result (see expected_text).
    state = {"modes": list(MODES), "failed": False}

    def write():
        with open(out_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def next_mode():
        if not state["modes"]:
            lines.append("FAILED" if state["failed"] else "ALL OK")
            write()
            app.exit(1 if state["failed"] else 0)
            return
        m = state["modes"].pop(0)
        box.clear()
        box.raise_()
        box.activateWindow()
        backend.activate_self()
        box.setFocus()

        def go():
            run = TypeRun(backend, actions_for(m), SELFTEST_SPEED, lambda i, n: None,
                          lambda ok, msg: QTimer.singleShot(400, lambda: check(m, ok, msg)))
            state["run"] = run
            run.start()

        QTimer.singleShot(800, go)

    def check(m, ok, msg):
        got = box.toPlainText()
        want = expected_text(m)
        same = got == want
        if same:
            res = "OK"
        else:
            g, w = got.split("\n"), want.split("\n")
            k = next((i for i in range(min(len(g), len(w))) if g[i] != w[i]), min(len(g), len(w)))
            first = f"first difference at line {k + 1}: got {g[k] if k < len(g) else '(none)'!r}"
            res = ("FAIL, " if m in must_match else "differs (expected here), ") + first
            if m in must_match:
                state["failed"] = True
        lines.append(f"mode {m} ({MODES[m]}): {res} [{msg}]")
        write()
        next_mode()

    QTimer.singleShot(1500, next_mode)
    QTimer.singleShot(600000, lambda: (lines.append("TIMEOUT"), write(), app.exit(1)))


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    backend = rt.make_backend()
    out = os.environ.get("SAS_TEST_SELFTEST")
    if out:
        sys.exit(run_selftest(app, backend, out) or app.exec())
    w = Window(backend)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
