#!/usr/bin/env python3
"""
Remote Typer for macOS - by Niaz
================================
Sends code (SAS, Python, ...) to a remote desktop window (Citrix, VMware,
Microsoft Remote Desktop, a browser...) in one of two ways:

  * Paste in chunks (default): copies N lines at a time to the clipboard and
    presses Cmd+V, with pauses in between. For remote sessions that accept paste.
  * Type key by key: presses one key per character, like a person typing.
    For remote sessions where paste is blocked.

Stop at any time: press Esc, or move the pointer to the top-left corner of the
screen. It also pauses if you switch to another app or hold Cmd/Ctrl/Option/Shift.

macOS must allow the app to control the keyboard:
System Settings > Privacy & Security > Accessibility.
"""

import os
import sys
import time

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSpinBox, QStackedWidget,
    QVBoxLayout, QWidget,
)

APP_NAME = "Remote Typer"
AUTHOR = "Niaz"
APP_VERSION = "2.0"
IS_MAC = sys.platform == "darwin"

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

# code point -> replacement: curly quotes, primes, dashes, odd spaces, ellipsis, invisible marks
REPLACEMENTS = {chr(cp): rep for cp, rep in (
    (0x2018, "'"), (0x2019, "'"), (0x201A, "'"), (0x201B, "'"), (0x2032, "'"),
    (0x201C, '"'), (0x201D, '"'), (0x201E, '"'), (0x2033, '"'),
    (0x2013, "-"), (0x2014, "-"), (0x2212, "-"), (0x2010, "-"), (0x2011, "-"),
    (0x00A0, " "), (0x2009, " "), (0x202F, " "), (0x2007, " "),
    (0x2026, "..."),
    (0xFEFF, ""), (0x200B, ""), (0x200C, ""), (0x200D, ""),
)}

LINE_ENDINGS = [
    ("Return (CR)", "\r"),
    ("Newline (LF)", "\n"),
    ("Windows (CRLF)", "\r\n"),
]


def normalise(raw, fix_smart_quotes=True):
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    if fix_smart_quotes:
        for bad, good in REPLACEMENTS.items():
            text = text.replace(bad, good)
    return text


def prepare_for_typing(text, tabs_to_spaces=True, tab_width=4, strip_indent=False):
    lines = []
    for line in text.split("\n"):
        if tabs_to_spaces:
            line = line.expandtabs(tab_width)
        if strip_indent:
            line = line.lstrip(" \t")
        lines.append(line)
    return "\n".join(lines)


def make_chunks(text, lines_per_chunk, eol):
    """Split into chunks of N lines; every chunk ends with a line break."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    n = max(1, int(lines_per_chunk))
    return [eol.join(lines[i:i + n]) + eol for i in range(0, len(lines), n)]


def non_ascii_chars(text):
    return sorted({c for c in text if c not in "\n\t" and not (32 <= ord(c) < 127)})


def fmt_duration(sec):
    sec = int(round(sec))
    if sec < 60:
        return f"{sec} s"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m} min {s:02d} s"
    h, m = divmod(m, 60)
    return f"{h} h {m:02d} min"


def clean_path(p):
    """Accepts paths copied from Finder or Terminal: quotes, escaped spaces, file:// URLs."""
    p = p.strip()
    if len(p) >= 2 and p[0] == p[-1] and p[0] in "'\"":
        p = p[1:-1]
    if p.startswith("file://"):
        p = QUrl(p).toLocalFile()
    p = p.replace("\\ ", " ")
    return os.path.expanduser(p)


def read_code_file(path):
    with open(path, "rb") as f:
        data = f.read()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


# ---------------------------------------------------------------------------
# macOS keyboard / clipboard backend
# ---------------------------------------------------------------------------

KC_RETURN, KC_TAB, KC_SPACE, KC_ESC = 36, 48, 49, 53
KC_COMMAND, KC_SHIFT, KC_V = 55, 56, 9
FLAG_CAPS, FLAG_SHIFT, FLAG_CONTROL = 0x10000, 0x20000, 0x40000
FLAG_OPTION, FLAG_COMMAND = 0x80000, 0x100000

# Virtual key codes of the US (ANSI) keyboard. The remote computer turns them
# into characters with ITS keyboard layout, so both sides should use "US".
US_KEYS = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37, "j": 38,
    "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
    "`": 50, " ": KC_SPACE,
}
US_SHIFTED = {
    "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8",
    "(": "9", ")": "0", "_": "-", "+": "=", "{": "[", "}": "]", "|": "\\", ":": ";",
    '"': "'", "<": ",", ">": ".", "?": "/", "~": "`",
}


def key_for_char(ch):
    """Returns (keycode, needs_shift) for a US keyboard, or None."""
    if ch in US_KEYS:
        return US_KEYS[ch], False
    if ch in US_SHIFTED:
        return US_KEYS[US_SHIFTED[ch]], True
    if "A" <= ch <= "Z":
        return US_KEYS[ch.lower()], True
    return None


class MacBackend:
    """Everything that talks to macOS. Replaced by a fake one in tests."""

    def __init__(self):
        import AppKit
        import ApplicationServices
        import Quartz
        self.Q, self.AK, self.AS = Quartz, AppKit, ApplicationServices
        self.src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        self.last_injection = 0.0

    # permissions
    def trusted(self, prompt=False):
        if prompt:
            opts = {self.AS.kAXTrustedCheckOptionPrompt: True}
            return bool(self.AS.AXIsProcessTrustedWithOptions(opts))
        return bool(self.AS.AXIsProcessTrusted())

    # keyboard
    def _key(self, keycode, down, flags):
        Q = self.Q
        ev = Q.CGEventCreateKeyboardEvent(self.src, keycode, down)
        Q.CGEventSetFlags(ev, flags)
        Q.CGEventPost(Q.kCGHIDEventTap, ev)
        self.last_injection = time.monotonic()

    def tap(self, keycode, mods=(), hold=0.005):
        flags = 0
        for mk, mf in mods:
            flags |= mf
            self._key(mk, True, flags)
            time.sleep(hold)
        self._key(keycode, True, flags)
        time.sleep(hold)
        self._key(keycode, False, flags)
        for mk, mf in reversed(mods):
            time.sleep(hold)
            flags &= ~mf
            self._key(mk, False, flags)

    def _unicode(self, ch, hold):
        Q = self.Q
        n = len(ch.encode("utf-16-le")) // 2
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(self.src, 0, down)
            Q.CGEventKeyboardSetUnicodeString(ev, n, ch)
            Q.CGEventSetFlags(ev, 0)
            Q.CGEventPost(Q.kCGHIDEventTap, ev)
            if down:
                time.sleep(hold)
        self.last_injection = time.monotonic()

    def type_char(self, ch, hold):
        if ch == "\n":
            self.tap(KC_RETURN, hold=hold)
        elif ch == "\t":
            self.tap(KC_TAB, hold=hold)
        else:
            k = key_for_char(ch)
            if k:
                code, shift = k
                self.tap(code, [(KC_SHIFT, FLAG_SHIFT)] if shift else [], hold)
            else:
                self._unicode(ch, hold)

    def paste(self):
        self.tap(KC_V, [(KC_COMMAND, FLAG_COMMAND)], hold=0.03)

    def shift_enter(self):
        self.tap(KC_RETURN, [(KC_SHIFT, FLAG_SHIFT)], hold=0.03)

    # clipboard
    def set_clipboard(self, text):
        pb = self.AK.NSPasteboard.generalPasteboard()
        pb.clearContents()
        return bool(pb.setString_forType_(text, self.AK.NSPasteboardTypeString))

    def get_clipboard(self):
        pb = self.AK.NSPasteboard.generalPasteboard()
        s = pb.stringForType_(self.AK.NSPasteboardTypeString)
        return None if s is None else str(s)

    # state of the computer
    def frontmost(self):
        app = self.AK.NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return None, ""
        return int(app.processIdentifier()), str(app.localizedName() or "")

    def esc_down(self):
        Q = self.Q
        try:
            return bool(Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, KC_ESC))
        except Exception:
            return False

    def _flags(self):
        Q = self.Q
        return int(Q.CGEventSourceFlagsState(Q.kCGEventSourceStateHIDSystemState))

    def held_modifier(self):
        if time.monotonic() - self.last_injection < 0.15:
            return None  # our own Shift/Cmd may still be settling
        f = self._flags()
        for flag, name in ((FLAG_COMMAND, "Command"), (FLAG_CONTROL, "Control"),
                           (FLAG_OPTION, "Option"), (FLAG_SHIFT, "Shift")):
            if f & flag:
                return name
        return None

    def caps_lock_on(self):
        return bool(self._flags() & FLAG_CAPS)

    def mouse_in_corner(self):
        screens = self.AK.NSScreen.screens()
        if not screens:
            return False
        fr = screens[0].frame()
        p = self.AK.NSEvent.mouseLocation()
        top = fr.origin.y + fr.size.height
        return p.x <= fr.origin.x + 3 and p.y >= top - 3

    def beep(self):
        self.AK.NSBeep()


# ---------------------------------------------------------------------------
# The job runner (timer-driven, runs on the GUI thread)
# ---------------------------------------------------------------------------

class Job:
    def __init__(self, mode, payload, settings, label):
        self.mode = mode          # "paste" or "type"
        self.payload = payload    # list of chunks (paste) or text (type)
        self.s = settings
        self.label = label
        self.pos = 0
        self.total = len(payload)

    def finished(self):
        return self.pos >= self.total


class Runner(QObject):
    progress = Signal(int, int)
    done = Signal(str, str)   # kind: done / paused / stopped / error ; message

    def __init__(self, backend):
        super().__init__()
        self.b = backend
        self.job = None
        self.target_pid = None
        self.saved_clip = None
        self.running = False
        self._stop_req = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._step)
        self.phase = None

    def start(self, job, target_pid):
        self.job, self.target_pid = job, target_pid
        self._stop_req = False
        self.running = True
        self.saved_clip = None
        if job.mode == "paste" and job.s["restore_clipboard"]:
            try:
                self.saved_clip = self.b.get_clipboard()
            except Exception:
                self.saved_clip = None
        self.phase = "copy" if job.mode == "paste" else "type"
        self._later(0)

    def stop(self):
        if self.running:
            self._stop_req = True
            self.timer.stop()
            self._finish("stopped", "Stopped.")

    def _later(self, seconds):
        self.timer.start(max(0, int(seconds * 1000)))

    def _safety(self):
        if self._stop_req:
            return "stopped", "Stopped."
        if self.b.esc_down():
            return "stopped", "Stopped (Esc pressed)."
        if self.b.mouse_in_corner():
            return "stopped", "Stopped (pointer in the top-left corner)."
        held = self.b.held_modifier()
        if held:
            return "paused", f"Paused: the {held} key is held down."
        if self.job.s["pause_on_focus_change"]:
            pid, _ = self.b.frontmost()
            if pid != self.target_pid:
                return "paused", "Paused: you switched to another app."
        return None

    def _step(self):
        if not self.running:
            return
        job, s = self.job, self.job.s
        try:
            if self.phase in ("copy", "type", "paste_key", "shift_enter"):
                problem = self._safety()
                if problem:
                    self._finish(*problem)
                    return

            if self.phase == "type":
                ch = job.payload[job.pos]
                self.b.type_char(ch, s["hold_ms"] / 1000.0)
                job.pos += 1
                if ch == "\n" or job.pos % 5 == 0 or job.finished():
                    self.progress.emit(job.pos, job.total)
                if job.finished():
                    self._after_last()
                    return
                extra = s["newline_ms"] if ch == "\n" else 0
                self._later((s["char_delay_ms"] + extra) / 1000.0)

            elif self.phase == "copy":
                if not self.b.set_clipboard(job.payload[job.pos]):
                    self._finish("error", "Could not put the text on the clipboard.")
                    return
                self.phase = "paste_key"
                self._later(s["clip_wait_s"])

            elif self.phase == "paste_key":
                self.b.paste()
                job.pos += 1
                self.progress.emit(job.pos, job.total)
                if job.finished():
                    self._after_last()
                    return
                self.phase = "copy"
                self._later(0.2 + s["chunk_pause_s"])

            elif self.phase == "shift_enter":
                self.b.shift_enter()
                self._finish("done", "Finished, and pressed Shift+Enter.")
        except Exception as exc:
            self._finish("error", f"{type(exc).__name__}: {exc}")

    def _after_last(self):
        if self.job.s["shift_enter"]:
            self.phase = "shift_enter"
            self._later(0.6)
        else:
            self._finish("done", "Finished.")

    def _finish(self, kind, msg):
        self.running = False
        self.timer.stop()
        if self.saved_clip is not None:
            clip, self.saved_clip = self.saved_clip, None
            # Wait before restoring: the remote app may still be reading the clipboard.
            QTimer.singleShot(1500, lambda: self._restore(clip))
        self.done.emit(kind, msg)

    def _restore(self, clip):
        try:
            self.b.set_clipboard(clip)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Widgets
# ---------------------------------------------------------------------------

def first_local_file(mime):
    if mime.hasUrls():
        for url in mime.urls():
            if url.isLocalFile():
                return url.toLocalFile()
    return None


class CodeEditor(QPlainTextEdit):
    fileDropped = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("editor")
        self.setAcceptDrops(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        font.setPointSize(13)
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.setPlaceholderText(
            "Drop a code file here, paste your code, or type a file path above and press Load.")
        pal = self.palette()
        pal.setColor(QPalette.PlaceholderText, QColor("#7C8AA5"))
        self.setPalette(pal)

    def _set_dragging(self, on):
        self.setProperty("dragging", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if first_local_file(e.mimeData()):
            self._set_dragging(True)
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if first_local_file(e.mimeData()):
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dragLeaveEvent(self, e):
        self._set_dragging(False)
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        self._set_dragging(False)
        path = first_local_file(e.mimeData())
        if path:
            e.acceptProposedAction()
            self.fileDropped.emit(path)
        else:
            super().dropEvent(e)


class PathEdit(QLineEdit):
    fileDropped = Signal(str)

    def dragEnterEvent(self, e):
        if first_local_file(e.mimeData()):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dropEvent(self, e):
        path = first_local_file(e.mimeData())
        if path:
            e.acceptProposedAction()
            self.fileDropped.emit(path)
        else:
            super().dropEvent(e)


def card():
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(10)
    return f, lay


def section(text):
    lab = QLabel(text.upper())
    lab.setObjectName("section")
    return lab


def hint(text):
    lab = QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    return lab


STYLE = """
QWidget { font-size: 13px; color: #1F2937; }
#root { background: #F3F4FA; }
#card { background: #FFFFFF; border: 1px solid #E4E7F0; border-radius: 14px; }
#title { font-size: 24px; font-weight: 700; color: #111827; }
#byline { color: #4F46E5; background: #ECEBFF; border-radius: 11px;
          padding: 3px 12px; font-weight: 700; font-size: 12px; }
#subtitle, #hint { color: #6B7280; }
#hint { font-size: 12px; }
#section { font-size: 11px; font-weight: 700; color: #8A90A2; letter-spacing: 1px; }
#logo { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4F46E5, stop:1 #9333EA);
        color: white; border-radius: 14px; font-size: 24px; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #F8F9FC; border: 1px solid #D8DCE8; border-radius: 8px; padding: 5px 8px; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid #6366F1; background: #FFFFFF; }
#editor { background: #0F172A; color: #E2E8F0; border: 2px solid #0F172A;
          border-radius: 12px; padding: 10px; selection-background-color: #4F46E5; }
#editor[dragging="true"] { border: 2px dashed #A5B4FC; background: #1E1B4B; }
QPushButton { background: #EEF0F6; border: 1px solid #D8DCE8; border-radius: 8px;
              padding: 6px 14px; font-weight: 600; }
QPushButton:hover { background: #E2E5F0; }
QPushButton:disabled { color: #A3A8B8; background: #F3F4F8; }
#primary { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:1 #7C3AED);
           color: #FFFFFF; border: none; border-radius: 11px; font-size: 15px;
           font-weight: 700; padding: 12px 30px; }
#primary:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4338CA, stop:1 #6D28D9); }
#primary:disabled { background: #C9CBEA; color: #FFFFFF; }
#danger { color: #B42318; background: #FEF3F2; border: 1px solid #FECDCA; }
#danger:hover { background: #FEE4E2; }
#danger:disabled { color: #A3A8B8; background: #F3F4F8; border: 1px solid #E4E7F0; }
QSpinBox, QDoubleSpinBox { padding-right: 22px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border;
    subcontrol-position: top right; width: 20px; border: none; background: transparent; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border;
    subcontrol-position: bottom right; width: 20px; border: none; background: transparent; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url(@UP@); width: 10px; height: 6px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url(@DOWN@); width: 10px; height: 6px; }
QComboBox { padding-right: 24px; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { image: url(@DOWN@); width: 10px; height: 6px; }
#segWrap { background: #EEF0F6; border-radius: 11px; }
#seg { background: transparent; border: 1px solid transparent; border-radius: 9px;
       padding: 9px 16px; color: #4B5563; font-size: 13px; }
#seg:hover { color: #111827; }
#seg:checked { background: #FFFFFF; color: #4338CA; border: 1px solid #DCDFF5; }
QProgressBar { background: #E6E8F1; border: none; border-radius: 4px; }
QProgressBar::chunk { border-radius: 4px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4F46E5, stop:1 #9333EA); }
#banner { background: #FFF7ED; border: 1px solid #FED7AA; border-radius: 12px; }
#chipOk { color: #067647; background: #ECFDF3; border-radius: 11px; padding: 4px 12px;
          font-weight: 600; font-size: 12px; }
#chipWarn { color: #B54708; background: #FFFAEB; border-radius: 11px; padding: 4px 12px;
            font-weight: 600; font-size: 12px; }
#status { font-size: 13px; color: #374151; }
#footer { color: #9AA0B1; font-size: 11px; }
"""


def arrow_images():
    """Draws small arrow images for the number boxes (Qt style sheets need image files)."""
    import tempfile
    from PySide6.QtGui import QPainter, QPixmap, QPolygonF
    from PySide6.QtCore import QPointF
    folder = tempfile.mkdtemp(prefix="remotetyper-")
    paths = {}
    for name, pts in (("up", [(0, 6), (5, 0), (10, 6)]), ("down", [(0, 0), (5, 6), (10, 0)])):
        pm = QPixmap(20, 12)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#6B7280"))
        p.drawPolygon(QPolygonF([QPointF(x * 2, y * 2) for x, y in pts]))
        p.end()
        pm.setDevicePixelRatio(2)
        path = os.path.join(folder, f"{name}.png")
        pm.save(path)
        paths[name] = path.replace("\\", "/")
    return paths


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self, backend):
        super().__init__()
        self.b = backend
        self.runner = Runner(backend)
        self.runner.progress.connect(self.on_progress)
        self.runner.done.connect(self.on_done)
        self.qs = QSettings(AUTHOR, "RemoteTyper")
        self.job = None
        self.loaded_path = None
        self.loaded_text = None
        self.loaded_mtime = None
        self.countdown_left = 0
        self.count_timer = QTimer(self)
        self.count_timer.timeout.connect(self._tick)
        self._settings_for_run = None

        self.setWindowTitle(f"{APP_NAME} — by {AUTHOR}")
        self.resize(1000, 820)
        self.setMinimumSize(820, 680)
        self.setAcceptDrops(True)
        self._build()
        self._load_settings()
        self.refresh_access()
        self.access_timer = QTimer(self)
        self.access_timer.timeout.connect(self.refresh_access)
        self.access_timer.start(3000)
        self.update_stats()
        last = self.qs.value("last_path", "", str)
        if last and os.path.isfile(last):
            self.load_file(last, quiet=True)

    # ---- layout ------------------------------------------------------------
    def _build(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(22, 18, 22, 14)
        outer.setSpacing(14)

        # header
        head = QHBoxLayout()
        logo = QLabel("⌨")
        logo.setObjectName("logo")
        logo.setFixedSize(48, 48)
        logo.setAlignment(Qt.AlignCenter)
        head.addWidget(logo)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        trow = QHBoxLayout()
        trow.setSpacing(10)
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        byline = QLabel(f"by {AUTHOR}")
        byline.setObjectName("byline")
        trow.addWidget(title)
        trow.addWidget(byline, 0, Qt.AlignVCenter)
        trow.addStretch()
        titles.addLayout(trow)
        sub = QLabel("Sends your code to a remote desktop: pasted in chunks or typed key by key.")
        sub.setObjectName("subtitle")
        titles.addWidget(sub)
        head.addLayout(titles, 1)
        self.chip = QLabel()
        head.addWidget(self.chip, 0, Qt.AlignTop)
        outer.addLayout(head)

        # accessibility banner
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(14, 10, 14, 10)
        btxt = QLabel("<b>One-time setup:</b> macOS must allow Remote Typer to control the keyboard. "
                      "Turn it on in System Settings › Privacy &amp; Security › Accessibility, "
                      "then quit and reopen Remote Typer.")
        btxt.setWordWrap(True)
        bl.addWidget(btxt, 1)
        bopen = QPushButton("Open Settings")
        bopen.clicked.connect(self.ask_access)
        bl.addWidget(bopen)
        outer.addWidget(self.banner)

        # source card
        src, sl = card()
        sl.addWidget(section("Code"))
        prow = QHBoxLayout()
        self.path_edit = PathEdit()
        self.path_edit.setPlaceholderText("File path, e.g. ~/Downloads/Code & Scripts/paste_material.py")
        self.path_edit.returnPressed.connect(self.load_from_field)
        self.path_edit.fileDropped.connect(self.load_file)
        prow.addWidget(self.path_edit, 1)
        for text, slot in (("Load", self.load_from_field), ("Browse…", self.browse),
                           ("↻ Reload", self.reload_file)):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            prow.addWidget(btn)
            if text.startswith("↻"):
                self.reload_btn = btn
        sl.addLayout(prow)
        self.editor = CodeEditor()
        self.editor.setMinimumHeight(220)
        self.editor.fileDropped.connect(self.load_file)
        self.editor.textChanged.connect(self.on_text_changed)
        sl.addWidget(self.editor, 1)
        srow = QHBoxLayout()
        self.stats = QLabel()
        self.stats.setObjectName("hint")
        self.file_label = QLabel()
        self.file_label.setObjectName("hint")
        srow.addWidget(self.stats)
        srow.addStretch()
        srow.addWidget(self.file_label)
        clear = QPushButton("Clear")
        clear.clicked.connect(self.clear_text)
        srow.addWidget(clear)
        sl.addLayout(srow)
        outer.addWidget(src, 1)

        # method + options side by side
        row = QHBoxLayout()
        row.setSpacing(14)

        mcard, ml = card()
        ml.addWidget(section("Method"))
        seg_wrap = QFrame()
        seg_wrap.setObjectName("segWrap")
        sw = QHBoxLayout(seg_wrap)
        sw.setContentsMargins(4, 4, 4, 4)
        sw.setSpacing(4)
        self.seg_paste = QPushButton("📋  Paste in chunks")
        self.seg_type = QPushButton("⌨  Type key by key")
        self.mode_group = QButtonGroup(self)
        for i, btn in enumerate((self.seg_paste, self.seg_type)):
            btn.setObjectName("seg")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            self.mode_group.addButton(btn, i)
            sw.addWidget(btn, 1)
        self.seg_paste.setChecked(True)
        self.mode_group.idToggled.connect(self.on_mode_changed)
        ml.addWidget(seg_wrap)
        self.mode_hint = hint("")
        ml.addWidget(self.mode_hint)

        self.stack = QStackedWidget()
        # paste settings
        pw = QWidget()
        pg = QGridLayout(pw)
        pg.setContentsMargins(0, 4, 0, 0)
        pg.setHorizontalSpacing(12)
        pg.setVerticalSpacing(8)
        self.chunk_lines = self._spin(1, 1000, 20)
        self.clip_wait = self._dspin(0.1, 10.0, 0.5, 0.1, " s")
        self.chunk_pause = self._dspin(0.0, 30.0, 0.8, 0.1, " s")
        self.eol_combo = QComboBox()
        for label, _ in LINE_ENDINGS:
            self.eol_combo.addItem(label)
        self.restore_clip = QCheckBox("Put my original clipboard back afterwards")
        self.restore_clip.setChecked(True)
        pg.addWidget(QLabel("Lines per chunk"), 0, 0)
        pg.addWidget(self.chunk_lines, 0, 1)
        pg.addWidget(QLabel("Wait after copying"), 0, 2)
        pg.addWidget(self.clip_wait, 0, 3)
        pg.addWidget(QLabel("Pause between chunks"), 1, 0)
        pg.addWidget(self.chunk_pause, 1, 1)
        pg.addWidget(QLabel("Line breaks"), 1, 2)
        pg.addWidget(self.eol_combo, 1, 3)
        pg.addWidget(self.restore_clip, 2, 0, 1, 4)
        pg.setColumnStretch(4, 1)
        self.stack.addWidget(pw)
        # type settings
        tw = QWidget()
        tg = QGridLayout(tw)
        tg.setContentsMargins(0, 4, 0, 0)
        tg.setHorizontalSpacing(12)
        tg.setVerticalSpacing(8)
        self.char_delay = self._spin(0, 2000, 20, " ms")
        self.hold = self._spin(0, 500, 5, " ms")
        self.newline_extra = self._spin(0, 5000, 80, " ms", step=10)
        self.tabs_spaces = QCheckBox("Tabs → spaces")
        self.tabs_spaces.setChecked(True)
        self.strip_indent = QCheckBox("Remove indentation (editor auto-indents)")
        tg.addWidget(QLabel("Delay between keys"), 0, 0)
        tg.addWidget(self.char_delay, 0, 1)
        tg.addWidget(QLabel("Key hold time"), 0, 2)
        tg.addWidget(self.hold, 0, 3)
        tg.addWidget(QLabel("Extra pause after Enter"), 1, 0)
        tg.addWidget(self.newline_extra, 1, 1)
        tg.addWidget(self.tabs_spaces, 1, 2, 1, 2)
        tg.addWidget(self.strip_indent, 2, 0, 1, 4)
        tg.setColumnStretch(4, 1)
        self.stack.addWidget(tw)
        ml.addWidget(self.stack)
        ml.addStretch()
        row.addWidget(mcard, 3)

        ocard, ol = card()
        ol.addWidget(section("Options"))
        drow = QHBoxLayout()
        drow.addWidget(QLabel("Start after"))
        self.countdown = self._spin(1, 120, 5, " s")
        drow.addWidget(self.countdown)
        drow.addStretch()
        ol.addLayout(drow)
        self.shift_enter = QCheckBox("Press Shift+Enter at the end (run cell)")
        self.shift_enter.setChecked(True)
        self.smart_quotes = QCheckBox("Replace curly quotes and dashes")
        self.smart_quotes.setChecked(True)
        self.pause_focus = QCheckBox("Pause if I switch to another app")
        self.pause_focus.setChecked(True)
        self.on_top = QCheckBox("Keep this window on top")
        self.on_top.setChecked(True)
        self.on_top.toggled.connect(self.apply_on_top)
        self.beep = QCheckBox("Beep during the countdown")
        self.beep.setChecked(True)
        for cb in (self.shift_enter, self.smart_quotes, self.pause_focus, self.on_top, self.beep):
            ol.addWidget(cb)
        ol.addStretch()
        row.addWidget(ocard, 2)
        outer.addLayout(row)

        # actions
        arow = QHBoxLayout()
        arow.setSpacing(10)
        self.start_btn = QPushButton("▶  Start")
        self.start_btn.setObjectName("primary")
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.setMinimumWidth(260)
        self.start_btn.clicked.connect(self.start)
        self.over_btn = QPushButton("Start over")
        self.over_btn.clicked.connect(self.start_over)
        self.stop_btn = QPushButton("■  Stop")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.clicked.connect(self.stop)
        arow.addWidget(self.start_btn)
        arow.addWidget(self.over_btn)
        arow.addWidget(self.stop_btn)
        right = QVBoxLayout()
        right.setSpacing(6)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.status = QLabel("Load or paste your code, then press Start.")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        right.addWidget(self.status)
        right.addWidget(self.progress)
        arow.addLayout(right, 1)
        outer.addLayout(arow)

        foot = QHBoxLayout()
        f1 = QLabel("Stop anytime: press Esc, or move the pointer to the top-left corner of the screen.")
        f1.setObjectName("footer")
        f2 = QLabel(f"{APP_NAME} {APP_VERSION} · made by {AUTHOR}")
        f2.setObjectName("footer")
        foot.addWidget(f1)
        foot.addStretch()
        foot.addWidget(f2)
        outer.addLayout(foot)

        for w in (self.chunk_lines, self.clip_wait, self.chunk_pause, self.char_delay,
                  self.hold, self.newline_extra):
            w.valueChanged.connect(self.update_stats)
        for w in (self.tabs_spaces, self.strip_indent, self.smart_quotes):
            w.toggled.connect(self.update_stats)
        self.on_mode_changed()
        self.set_running(False)

    def _spin(self, lo, hi, val, suffix="", step=1):
        w = QSpinBox()
        w.setRange(lo, hi)
        w.setValue(val)
        w.setSingleStep(step)
        w.setSuffix(suffix)
        w.setMinimumWidth(90)
        return w

    def _dspin(self, lo, hi, val, step, suffix=""):
        w = QDoubleSpinBox()
        w.setRange(lo, hi)
        w.setDecimals(1)
        w.setSingleStep(step)
        w.setValue(val)
        w.setSuffix(suffix)
        w.setMinimumWidth(90)
        return w

    # ---- settings persistence ----------------------------------------------
    SPINS = ("chunk_lines", "clip_wait", "chunk_pause", "char_delay", "hold",
             "newline_extra", "countdown")
    CHECKS = ("restore_clip", "tabs_spaces", "strip_indent", "shift_enter", "smart_quotes",
              "pause_focus", "on_top", "beep")

    def _load_settings(self):
        for name in self.SPINS:
            w = getattr(self, name)
            v = self.qs.value(name)
            if v is not None:
                try:
                    w.setValue(float(v) if isinstance(w, QDoubleSpinBox) else int(float(v)))
                except (TypeError, ValueError):
                    pass
        for name in self.CHECKS:
            v = self.qs.value(name)
            if v is not None:
                getattr(self, name).setChecked(str(v).lower() in ("true", "1"))
        self.eol_combo.setCurrentIndex(int(self.qs.value("eol", 0)))
        (self.seg_type if self.qs.value("mode", "paste") == "type" else self.seg_paste).setChecked(True)
        self.apply_on_top(self.on_top.isChecked())

    def _save_settings(self):
        for name in self.SPINS:
            self.qs.setValue(name, getattr(self, name).value())
        for name in self.CHECKS:
            self.qs.setValue(name, getattr(self, name).isChecked())
        self.qs.setValue("eol", self.eol_combo.currentIndex())
        self.qs.setValue("mode", self.mode())
        if self.loaded_path:
            self.qs.setValue("last_path", self.loaded_path)

    def snapshot(self):
        return {
            "mode": self.mode(),
            "chunk_lines": self.chunk_lines.value(),
            "clip_wait_s": self.clip_wait.value(),
            "chunk_pause_s": self.chunk_pause.value(),
            "eol": LINE_ENDINGS[self.eol_combo.currentIndex()][1],
            "restore_clipboard": self.restore_clip.isChecked(),
            "char_delay_ms": self.char_delay.value(),
            "hold_ms": self.hold.value(),
            "newline_ms": self.newline_extra.value(),
            "tabs_to_spaces": self.tabs_spaces.isChecked(),
            "strip_indent": self.strip_indent.isChecked(),
            "countdown_s": self.countdown.value(),
            "shift_enter": self.shift_enter.isChecked(),
            "fix_smart_quotes": self.smart_quotes.isChecked(),
            "pause_on_focus_change": self.pause_focus.isChecked(),
            "beep": self.beep.isChecked(),
        }

    # ---- helpers ----------------------------------------------------------
    def mode(self):
        return "type" if self.seg_type.isChecked() else "paste"

    def apply_on_top(self, on):
        self.setWindowFlag(Qt.WindowStaysOnTopHint, bool(on))
        if self.isVisible():
            self.show()

    def set_status(self, msg):
        self.status.setText(msg)

    def set_running(self, running):
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.over_btn.setEnabled(not running and self.job is not None)
        self.editor.setReadOnly(running)
        for w in (self.seg_paste, self.seg_type):
            w.setEnabled(not running)

    def refresh_access(self):
        ok = self.b.trusted(prompt=False)
        self.banner.setVisible(not ok)
        if ok:
            self.chip.setObjectName("chipOk")
            self.chip.setText("●  Keyboard access on")
        else:
            self.chip.setObjectName("chipWarn")
            self.chip.setText("●  Keyboard access needed")
        self.chip.style().unpolish(self.chip)
        self.chip.style().polish(self.chip)
        return ok

    def ask_access(self):
        self.b.trusted(prompt=True)
        QDesktopServices.openUrl(QUrl(
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"))

    def source_text(self):
        cur = self.editor.textCursor()
        if cur.hasSelection():
            # Qt uses U+2029 as the paragraph separator inside selections
            return cur.selectedText().replace(chr(0x2029), "\n"), "the selected lines"
        return self.editor.toPlainText(), "all the code"

    def build_job(self, s):
        raw, label = self.source_text()
        text = normalise(raw, s["fix_smart_quotes"])
        if s["mode"] == "paste":
            payload = make_chunks(text, s["chunk_lines"], s["eol"])
        else:
            payload = prepare_for_typing(text, s["tabs_to_spaces"], 4, s["strip_indent"])
        return Job(s["mode"], payload, s, label)

    def estimate(self, job):
        s = job.s
        left = job.total - job.pos
        if job.mode == "paste":
            return left * (s["clip_wait_s"] + 0.25 + s["chunk_pause_s"])
        rest = job.payload[job.pos:]
        return (len(rest) * (s["char_delay_ms"] + 2 * s["hold_ms"])
                + rest.count("\n") * s["newline_ms"]) / 1000.0

    def update_stats(self, *_):
        s = self.snapshot()
        if self.job is not None and not self.job.finished():
            job, prefix = self.job, "Remaining"
        else:
            job, prefix = self.build_job(s), "Ready"
        text = self.editor.toPlainText()
        n_lines = len(text.splitlines())
        if job.mode == "paste":
            unit = f"{job.total - job.pos} chunk{'s' if job.total - job.pos != 1 else ''}"
        else:
            unit = f"{job.total - job.pos:,} keys"
        self.stats.setText(f"{n_lines:,} lines · {len(text):,} characters   ·   "
                           f"{prefix}: {unit}, about {fmt_duration(self.estimate(job))}")

    def on_mode_changed(self, *_):
        if self.mode() == "paste":
            self.stack.setCurrentIndex(0)
            self.mode_hint.setText("Copies a few lines at a time and presses ⌘V. Fast. "
                                   "Use it when the remote computer accepts paste.")
        else:
            self.stack.setCurrentIndex(1)
            self.mode_hint.setText("Presses one key per character, like a person typing. "
                                   "Slower. Use it when paste is blocked.")
        if self.job is not None and not self.runner.running:
            self.clear_job()
        self.update_stats()

    # ---- loading -----------------------------------------------------------
    def load_from_field(self):
        p = self.path_edit.text()
        if not p.strip():
            self.set_status("Type or paste a file path first, or use Browse….")
            return
        self.load_file(p)

    def browse(self):
        start = os.path.dirname(self.loaded_path) if self.loaded_path else os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(self, "Open a code file", start,
                                              "Code and text (*.py *.sas *.r *.R *.sql *.txt *.ipynb *.do *.log);;All files (*)")
        if path:
            self.load_file(path)

    def reload_file(self):
        if self.loaded_path:
            self.load_file(self.loaded_path)
        else:
            self.set_status("No file loaded yet.")

    def load_file(self, path, quiet=False):
        if self.runner.running:
            return
        path = clean_path(path)
        if not os.path.isfile(path):
            self.set_status(f"File not found: {path}")
            if not quiet:
                QMessageBox.warning(self, APP_NAME, f"This file does not exist:\n\n{path}")
            return
        try:
            content = read_code_file(path)
        except OSError as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not open the file:\n\n{exc}")
            return
        self.editor.setPlainText(content)
        self.loaded_path, self.loaded_text = path, content
        self.loaded_mtime = os.path.getmtime(path)
        self.path_edit.setText(path)
        self.file_label.setText(f"📄 {os.path.basename(path)}")
        self.qs.setValue("last_path", path)
        self.set_status(f"Loaded {os.path.basename(path)}.")

    def clear_text(self):
        self.editor.clear()
        self.loaded_path = self.loaded_text = self.loaded_mtime = None
        self.file_label.setText("")

    def on_text_changed(self):
        if self.runner.running:
            return
        if self.job is not None:
            self.clear_job()
            self.set_status("The code changed, so the next Start begins from the start.")
        if self.loaded_text is not None and self.editor.toPlainText() != self.loaded_text:
            self.file_label.setText(f"📄 {os.path.basename(self.loaded_path)} (edited here)")
        self.update_stats()

    def _refresh_from_disk(self):
        """Use the newest version of the loaded file if it changed and wasn't edited here."""
        if not self.loaded_path or self.editor.toPlainText() != self.loaded_text:
            return False
        try:
            mtime = os.path.getmtime(self.loaded_path)
        except OSError:
            return False
        if mtime != self.loaded_mtime:
            self.load_file(self.loaded_path, quiet=True)
            return True
        return False

    # ---- running -----------------------------------------------------------
    def clear_job(self):
        self.job = None
        self.start_btn.setText("▶  Start")
        self.over_btn.setEnabled(False)
        self.progress.setValue(0)

    def start(self):
        if not self.refresh_access():
            self.ask_access()
            QMessageBox.information(
                self, APP_NAME,
                "macOS has not allowed Remote Typer to control the keyboard yet.\n\n"
                "In System Settings › Privacy & Security › Accessibility, turn on "
                "Remote Typer. Then quit and reopen it.")
            return
        s = self.snapshot()
        reloaded = False
        if self.job is None or self.job.finished():
            reloaded = self._refresh_from_disk()
            job = self.build_job(s)
            if job.total == 0:
                self.set_status("There is no code to send.")
                return
            if job.mode == "type":
                odd = non_ascii_chars(job.payload)
                if odd:
                    shown = "  ".join(odd[:15])
                    ans = QMessageBox.question(
                        self, APP_NAME,
                        f"The code has {len(odd)} special character(s) that may not type "
                        f"correctly in a remote session:\n\n{shown}\n\nContinue anyway?")
                    if ans != QMessageBox.Yes:
                        return
            self.job = job
        else:
            self.job.s.update({k: v for k, v in s.items() if k not in ("mode", "chunk_lines", "eol")})
        if self.job.mode == "type" and self.b.caps_lock_on():
            QMessageBox.warning(self, APP_NAME, "Caps Lock is on. Turn it off, then press Start again.")
            return
        self._save_settings()
        self._settings_for_run = s
        self.progress.setMaximum(self.job.total)
        self.progress.setValue(self.job.pos)
        self.set_running(True)
        self.countdown_left = s["countdown_s"]
        note = "Loaded the newest version of the file. " if reloaded else ""
        self.set_status(note + "Click inside the remote window, where the code should go…")
        self._tick()
        self.count_timer.start(1000)

    def _tick(self):
        if self.countdown_left > 0:
            self.start_btn.setText(f"Starting in {self.countdown_left}…")
            if self._settings_for_run["beep"]:
                self.b.beep()
            self.countdown_left -= 1
            return
        self.count_timer.stop()
        self._launch()

    def _launch(self):
        pid, name = self.b.frontmost()
        if pid is None or pid == os.getpid():
            self.set_running(False)
            self.start_btn.setText("▶  Resume" if self.job.pos else "▶  Start")
            self.set_status("Not started: Remote Typer was still the active app. Press Start, "
                            "then click in the remote window before the countdown ends.")
            return
        if self.job.mode == "type" and self.b.caps_lock_on():
            self.set_running(False)
            self.set_status("Not started: Caps Lock is on.")
            return
        verb = "Pasting" if self.job.mode == "paste" else "Typing"
        where = f" from where it stopped" if self.job.pos else ""
        self.start_btn.setText(f"{verb}…")
        self.set_status(f"{verb} {self.job.label}{where} into {name or 'the active app'}.")
        self.runner.start(self.job, pid)

    def stop(self):
        if self.count_timer.isActive():
            self.count_timer.stop()
            self.set_running(False)
            self.start_btn.setText("▶  Resume" if self.job and self.job.pos else "▶  Start")
            if self.job and self.job.pos == 0:
                self.clear_job()
            self.set_status("Countdown cancelled.")
            return
        self.runner.stop()

    def start_over(self):
        self.clear_job()
        self.update_stats()
        self.set_status("Reset. The next Start begins from the start.")

    def on_progress(self, done, total):
        self.progress.setMaximum(total)
        self.progress.setValue(done)
        if self.job and self.job.mode == "paste":
            self.set_status(f"Pasting… chunk {done} of {total}")

    def on_done(self, kind, msg):
        job = self.job
        self.set_running(False)
        if kind == "done":
            unit = "chunks pasted" if job.mode == "paste" else "keys typed"
            self.set_status(f"✅  {msg} {job.total:,} {unit}.")
            self.clear_job()
            self.progress.setMaximum(1)
            self.progress.setValue(1)
        else:
            if job.mode == "paste":
                where = f"after chunk {job.pos} of {job.total}"
            else:
                done_text = job.payload[:job.pos]
                line = done_text.count("\n") + 1
                col = job.pos - (done_text.rfind("\n") + 1) + 1
                where = f"at line {line}, column {col}"
            icon = "⚠️" if kind == "error" else "⏸"
            self.set_status(f"{icon}  {msg} Stopped {where}. Press Resume to continue.")
            self.start_btn.setText("▶  Resume")
            self.over_btn.setEnabled(True)
            if kind == "error":
                QMessageBox.warning(self, APP_NAME, msg)
        self.update_stats()

    # ---- window-wide drag and drop ----------------------------------------
    def dragEnterEvent(self, e):
        if first_local_file(e.mimeData()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        path = first_local_file(e.mimeData())
        if path:
            e.acceptProposedAction()
            self.load_file(path)

    def closeEvent(self, e):
        self.runner.stop()
        self._save_settings()
        super().closeEvent(e)


def main(backend=None):
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(AUTHOR)
    app.setStyle("Fusion")
    arrows = arrow_images()
    app.setStyleSheet(STYLE.replace("@UP@", arrows["up"]).replace("@DOWN@", arrows["down"]))
    win = MainWindow(backend or MacBackend())
    win.show()
    if os.environ.get("REMOTE_TYPER_SELFTEST"):
        # Used by the build: proves the packaged app starts, then quits.
        print("selftest: window opened, keyboard access =", win.b.trusted(prompt=False))
        QTimer.singleShot(2000, app.quit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
