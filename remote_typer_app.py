#!/usr/bin/env python3
"""
Remote Typer
============
Sends code (SAS, Python, ...) into a remote desktop window (Citrix, VMware,
Microsoft Remote Desktop, a browser...) on Windows and macOS, in one of two ways:

  * Paste in chunks: copies N lines at a time to the clipboard and presses
    Ctrl+V / Cmd+V, with pauses in between. For remote sessions that accept paste.
  * Type key by key: presses one key per character, like a person typing.
    For remote sessions where paste is blocked.

Optional extras: start with a keyboard shortcut, send SAS steps or Jupyter cells
one block at a time, a test line, snippets, recent files and speed presets.
For typing into code editors (all off by default): undo the editor's automatic
indentation, remove brackets it added, or type the code into a file in a terminal.

Stop at any time: press Esc, or move the pointer to the top-left corner of the
screen. It also pauses if you switch to another window or hold a modifier key.

On macOS the app must be allowed to control the keyboard:
System Settings > Privacy & Security > Accessibility.
"""

import hashlib
import json
import os
import re
import sys
import time
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QByteArray, QObject, QRectF, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QActionGroup, QColor, QDesktopServices, QFont, QFontDatabase, QGuiApplication, QIcon,
    QPainter, QPalette, QPixmap, QTextCursor,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QBoxLayout, QButtonGroup, QCheckBox, QComboBox,
    QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSpinBox, QStackedWidget, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

APP_NAME = "Remote Typer"
APP_VERSION = "2.3"
CREATOR = "Niaz Chalabianloo"
COPYRIGHT_YEAR = "2026"
ORG = "RemoteTyper"
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

SHORTCUT_LABEL = "⌃⌥P (Control+Option+P)" if IS_MAC else "Ctrl+Alt+P"
PASTE_KEYS = "⌘V" if IS_MAC else "Ctrl+V"

TEST_LINE = "Remote Typer test: abc XYZ 0123456789 ~!@#$%^&*()_+-=[]{};:'\",.<>/?\\|`"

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

SPLITS = [
    ("Don't split (send everything)", "none"),
    ("SAS steps (ending in run; or quit;)", "sas"),
    ("Jupyter cells (# %% markers)", "cells"),
]

# name -> (lines per chunk, wait after copy s, pause between chunks s,
#          delay between keys ms, key hold ms, extra after Enter ms)
PRESETS = [
    ("Custom", None),
    ("Careful – slow connection", (10, 1.0, 1.5, 40, 15, 200)),
    ("Standard", (20, 0.5, 0.8, 20, 5, 80)),
    ("Quick – fast connection", (40, 0.2, 0.3, 8, 3, 30)),
]

SAS_END = re.compile(r"^\s*(run|quit)\s*;", re.IGNORECASE)
CELL_MARK = re.compile(r"^\s*#\s*%%")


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


def split_blocks(text, how):
    """Splits code into blocks: SAS steps (end at run;/quit;) or Jupyter cells (# %%).
    Returns a list of block texts without their final line break; blank blocks are dropped."""
    if how == "none":
        return [text] if text.strip() else []
    blocks, cur = [], []
    for line in text.split("\n"):
        if how == "cells" and CELL_MARK.match(line) and any(l.strip() for l in cur):
            blocks.append(cur)
            cur = []
        cur.append(line)
        if how == "sas" and SAS_END.match(line):
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return [b for b in ("\n".join(x) for x in blocks) if b.strip()]


def make_chunks(text, lines_per_chunk, eol):
    """Split into chunks of N lines; every chunk ends with a line break."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    n = max(1, int(lines_per_chunk))
    return [eol.join(lines[i:i + n]) + eol for i in range(0, len(lines), n)]


# A Python line that opens a block: "def f():", "if x:", "for a in b:  # note" ...
PY_BLOCK = re.compile(
    r"^\s*(def|class|if|elif|else|for|while|try|except|finally|with|async)\b.*:\s*(#.*)?$")


def looks_like_python(text, path=None):
    """True for a .py file, or for code where a line ending in ':' is followed by a deeper line."""
    if path and path.lower().endswith((".py", ".pyw")):
        return True
    lines = text.split("\n")
    for i, line in enumerate(lines[:-1]):
        if PY_BLOCK.match(line):
            nxt = next((l for l in lines[i + 1:] if l.strip()), "")
            if len(nxt) - len(nxt.lstrip(" \t")) > len(line) - len(line.lstrip(" \t")):
                return True
    return False


def shell_quote(name):
    """A file name as it must be typed at a Linux shell prompt."""
    if name.startswith("-"):
        name = "./" + name
    if re.fullmatch(r"[A-Za-z0-9_./~+-]+", name):
        return name
    return "'" + name.replace("'", "'\\''") + "'"


def wrap_for_file(text, name):
    """For "Type into a file": returns (what to type at a Linux shell prompt, SHA-256 of the file).

    The typed text is   cat > NAME <<'EOF'   then the code, EOF, and   sha256sum NAME.
    Between <<'EOF' and EOF the shell changes nothing, so the file is an exact copy."""
    body = text[:-1] if text.endswith("\n") else text
    lines = set(body.split("\n"))
    mark, n = "EOF", 0
    while mark in lines:
        n += 1
        mark = f"EOF_{n}"
    q = shell_quote(name)
    typed = f"cat > {q} <<'{mark}'\n{body}\n{mark}\nsha256sum {q}\n"
    return typed, hashlib.sha256((body + "\n").encode("utf-8")).hexdigest()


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
    """Accepts paths copied from Finder, Explorer or a terminal: quotes, escaped spaces, file:// URLs."""
    p = p.strip()
    if len(p) >= 2 and p[0] == p[-1] and p[0] in "'\"":
        p = p[1:-1]
    if p.startswith("file://"):
        p = QUrl(p).toLocalFile()
    if not IS_WIN:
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
# macOS backend
# ---------------------------------------------------------------------------

KC_RETURN, KC_TAB, KC_SPACE, KC_ESC = 36, 48, 49, 53
KC_COMMAND, KC_SHIFT, KC_V, KC_P = 55, 56, 9, 35
KC_CONTROL, KC_HOME, KC_END, KC_FORWARD_DELETE, KC_BACKSPACE = 59, 115, 119, 117, 51
FLAG_CAPS, FLAG_SHIFT, FLAG_CONTROL = 0x10000, 0x20000, 0x40000
FLAG_OPTION, FLAG_COMMAND = 0x80000, 0x100000
FLAG_FN = 0x800000  # set on Home, End and Delete, as a real keyboard does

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
    """Returns (mac keycode, needs_shift) for a US keyboard, or None."""
    if ch in US_KEYS:
        return US_KEYS[ch], False
    if ch in US_SHIFTED:
        return US_KEYS[US_SHIFTED[ch]], True
    if "A" <= ch <= "Z":
        return US_KEYS[ch.lower()], True
    return None


class MacBackend:
    platform = "mac"

    def __init__(self):
        import AppKit
        import ApplicationServices
        import Quartz
        self.Q, self.AK, self.AS = Quartz, AppKit, ApplicationServices
        self.src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        self.last_injection = 0.0
        self._monitor = None

    def trusted(self, prompt=False):
        if prompt:
            opts = {self.AS.kAXTrustedCheckOptionPrompt: True}
            return bool(self.AS.AXIsProcessTrustedWithOptions(opts))
        return bool(self.AS.AXIsProcessTrusted())

    def set_method(self, method):
        pass

    def set_target(self, key):
        pass

    # keyboard
    def _key(self, keycode, down, flags):
        Q = self.Q
        ev = Q.CGEventCreateKeyboardEvent(self.src, keycode, down)
        Q.CGEventSetFlags(ev, flags)
        Q.CGEventPost(Q.kCGHIDEventTap, ev)
        self.last_injection = time.monotonic()

    def tap(self, keycode, mods=(), hold=0.005, extra=0):
        flags = 0
        for mk, mf in mods:
            flags |= mf
            self._key(mk, True, flags)
            time.sleep(hold)
        self._key(keycode, True, flags | extra)
        time.sleep(hold)
        self._key(keycode, False, flags | extra)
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

    def select_line_start(self, hold):
        """Shift+Home. On Windows and Linux it selects from the cursor to the start of the line."""
        self.tap(KC_HOME, [(KC_SHIFT, FLAG_SHIFT)], max(hold, 0.01), FLAG_FN)

    def clear_line_start(self, hold):
        """Shift+Home, Space, Backspace: empties the line up to the cursor, also when it is empty."""
        hold = max(hold, 0.01)
        self.select_line_start(hold)
        time.sleep(0.03)
        self.tap(KC_SPACE, hold=hold)
        time.sleep(0.03)
        self.tap(KC_BACKSPACE, hold=hold)

    def delete_to_end(self, hold):
        """Ctrl+Shift+End, then Delete: on Windows and Linux it removes everything after the cursor."""
        hold = max(hold, 0.01)
        self.tap(KC_END, [(KC_CONTROL, FLAG_CONTROL), (KC_SHIFT, FLAG_SHIFT)], hold, FLAG_FN)
        time.sleep(0.05)
        self.tap(KC_FORWARD_DELETE, hold=hold, extra=FLAG_FN)

    def release_modifiers(self):
        pass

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

    def is_own(self, key):
        return key == os.getpid()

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

    # start shortcut: Control+Option+P, seen while another app is active
    def install_hotkey(self, callback, hwnd=None):
        self.remove_hotkey()
        AK = self.AK
        mask = getattr(AK, "NSEventMaskKeyDown", 1 << 10)

        def handler(event):
            try:
                flags = int(event.modifierFlags())
                if (int(event.keyCode()) == KC_P and flags & FLAG_CONTROL and flags & FLAG_OPTION
                        and not flags & (FLAG_COMMAND | FLAG_SHIFT)):
                    QTimer.singleShot(0, callback)
            except Exception:
                pass

        self._monitor = AK.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, handler)
        return self._monitor is not None

    def remove_hotkey(self):
        if self._monitor is not None:
            self.AK.NSEvent.removeMonitor_(self._monitor)
            self._monitor = None

    def activate_self(self):
        try:
            self.AK.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Windows backend (SendInput)
# ---------------------------------------------------------------------------

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, KEYEVENTF_SCANCODE = 0x0002, 0x0004, 0x0008
KEYEVENTF_EXTENDEDKEY = 0x0001
VK_SHIFT, VK_CONTROL, VK_MENU, VK_CAPITAL, VK_ESCAPE = 0x10, 0x11, 0x12, 0x14, 0x1B
VK_LWIN, VK_RWIN = 0x5B, 0x5C
SC_ENTER, SC_TAB, SC_LSHIFT, SC_LCTRL, SC_LALT = 0x1C, 0x0F, 0x2A, 0x1D, 0x38
SC_HOME, SC_END, SC_DELETE = 0x47, 0x4F, 0x53  # the separate keys: sent as "extended" keys
SC_SPACE, SC_BACKSPACE = 0x39, 0x0E
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x0001, 0x0002, 0x4000
WM_HOTKEY = 0x0312
HOTKEY_ID = 0xB001
CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR))


class KEYBDINPUT(ctypes.Structure):
    _fields_ = (("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR))


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = (("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD))


class _INPUTUNION(ctypes.Union):
    _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT))


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = (("type", wintypes.DWORD), ("u", _INPUTUNION))


class WinBackend:
    platform = "windows"

    def __init__(self):
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.winmm = ctypes.WinDLL("winmm")
        H = wintypes.HANDLE
        u.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
        u.SendInput.restype = wintypes.UINT
        u.VkKeyScanExW.argtypes = (wintypes.WCHAR, wintypes.HKL)
        u.VkKeyScanExW.restype = ctypes.c_short
        u.MapVirtualKeyExW.argtypes = (wintypes.UINT, wintypes.UINT, wintypes.HKL)
        u.MapVirtualKeyExW.restype = wintypes.UINT
        u.GetForegroundWindow.argtypes = ()
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetKeyboardLayout.argtypes = (wintypes.DWORD,)
        u.GetKeyboardLayout.restype = wintypes.HKL
        u.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        u.GetAsyncKeyState.restype = ctypes.c_short
        u.GetKeyState.argtypes = (ctypes.c_int,)
        u.GetKeyState.restype = ctypes.c_short
        u.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        u.GetCursorPos.restype = wintypes.BOOL
        u.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        u.GetWindowTextW.restype = ctypes.c_int
        u.MessageBeep.argtypes = (wintypes.UINT,)
        u.OpenClipboard.argtypes = (wintypes.HWND,)
        u.OpenClipboard.restype = wintypes.BOOL
        u.CloseClipboard.restype = wintypes.BOOL
        u.EmptyClipboard.restype = wintypes.BOOL
        u.SetClipboardData.argtypes = (wintypes.UINT, H)
        u.SetClipboardData.restype = H
        u.GetClipboardData.argtypes = (wintypes.UINT,)
        u.GetClipboardData.restype = H
        u.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        u.RegisterHotKey.restype = wintypes.BOOL
        u.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        u.UnregisterHotKey.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = (wintypes.HWND,)
        k.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
        k.GlobalAlloc.restype = H
        k.GlobalLock.argtypes = (H,)
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalUnlock.argtypes = (H,)
        k.GlobalFree.argtypes = (H,)
        k.GlobalFree.restype = H
        self.winmm.timeBeginPeriod.argtypes = (wintypes.UINT,)
        self.winmm.timeEndPeriod.argtypes = (wintypes.UINT,)
        self.u, self.k = u, k
        self.hkl = u.GetKeyboardLayout(0)
        self.method = "scancode"
        self.last_injection = 0.0
        self.hotkey_hwnd = None
        self.winmm.timeBeginPeriod(1)  # 1 ms timer resolution for accurate delays

    def trusted(self, prompt=False):
        return True

    def set_method(self, method):
        self.method = method

    def set_target(self, hwnd):
        tid = self.u.GetWindowThreadProcessId(hwnd, None) if hwnd else 0
        self.hkl = self.u.GetKeyboardLayout(tid) or self.u.GetKeyboardLayout(0)

    # keyboard
    @staticmethod
    def _ki(scan, flags):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.ki = KEYBDINPUT(0, scan, flags, 0, 0)
        return inp

    def _send(self, inp):
        arr = (INPUT * 1)(inp)
        if self.u.SendInput(1, arr, ctypes.sizeof(INPUT)) != 1:
            raise OSError(
                "Windows blocked the keystroke (SendInput failed, error "
                f"{ctypes.get_last_error()}). If the target program runs as "
                "administrator, Remote Typer must also run as administrator.")
        self.last_injection = time.monotonic()

    def _scan(self, sc, up=False, ext=False):
        self._send(self._ki(sc, KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)
                            | (KEYEVENTF_EXTENDEDKEY if ext else 0)))

    def tap_scan(self, sc, mods=(), hold=0.005, ext=False):
        for m in mods:
            self._scan(m)
            time.sleep(hold)
        self._scan(sc, ext=ext)
        time.sleep(hold)
        self._scan(sc, up=True, ext=ext)
        for m in reversed(mods):
            time.sleep(hold)
            self._scan(m, up=True)

    def tap_unicode(self, ch, hold):
        code = ord(ch)
        if code > 0xFFFF:
            code -= 0x10000
            units = (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF))
        else:
            units = (code,)
        for unit in units:
            self._send(self._ki(unit, KEYEVENTF_UNICODE))
            time.sleep(hold)
            self._send(self._ki(unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))

    def _scan_for(self, ch):
        res = self.u.VkKeyScanExW(ch, self.hkl)
        if res == -1:
            return None
        vk, state = res & 0xFF, (res >> 8) & 0xFF
        sc = self.u.MapVirtualKeyExW(vk, 0, self.hkl)
        if not sc:
            return None
        mods = []
        if state & 2:
            mods.append(SC_LCTRL)
        if state & 4:
            mods.append(SC_LALT)  # Ctrl+Alt = AltGr on some layouts
        if state & 1:
            mods.append(SC_LSHIFT)
        return sc, mods

    def type_char(self, ch, hold):
        if ch == "\n":
            self.tap_scan(SC_ENTER, hold=hold)
        elif ch == "\t":
            self.tap_scan(SC_TAB, hold=hold)
        elif self.method == "scancode" and (k := self._scan_for(ch)):
            self.tap_scan(k[0], k[1], hold)
        else:
            self.tap_unicode(ch, hold)

    def paste(self):
        k = self._scan_for("v")
        self.tap_scan(k[0] if k else 0x2F, [SC_LCTRL], hold=0.03)

    def shift_enter(self):
        self.tap_scan(SC_ENTER, [SC_LSHIFT], hold=0.03)

    def select_line_start(self, hold):
        """Shift+Home: selects from the cursor to the start of the line."""
        self.tap_scan(SC_HOME, [SC_LSHIFT], max(hold, 0.01), ext=True)

    def clear_line_start(self, hold):
        """Shift+Home, Space, Backspace: empties the line up to the cursor, also when it is empty."""
        hold = max(hold, 0.01)
        self.select_line_start(hold)
        time.sleep(0.03)
        self.tap_scan(SC_SPACE, hold=hold)
        time.sleep(0.03)
        self.tap_scan(SC_BACKSPACE, hold=hold)

    def delete_to_end(self, hold):
        """Ctrl+Shift+End, then Delete: removes everything after the cursor."""
        hold = max(hold, 0.01)
        self.tap_scan(SC_END, [SC_LCTRL, SC_LSHIFT], hold, ext=True)
        time.sleep(0.05)
        self.tap_scan(SC_DELETE, hold=hold, ext=True)

    def release_modifiers(self):
        for sc in (SC_LSHIFT, SC_LCTRL, SC_LALT):
            try:
                self._scan(sc, up=True)
            except OSError:
                pass

    # clipboard
    def _open_clipboard(self):
        for _ in range(25):
            if self.u.OpenClipboard(None):
                return True
            time.sleep(0.02)
        return False

    def set_clipboard(self, text):
        data = (text + "\0").encode("utf-16-le")
        h = self.k.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        p = self.k.GlobalLock(h)
        ctypes.memmove(p, data, len(data))
        self.k.GlobalUnlock(h)
        if not self._open_clipboard():
            self.k.GlobalFree(h)
            return False
        try:
            self.u.EmptyClipboard()
            if not self.u.SetClipboardData(CF_UNICODETEXT, h):
                self.k.GlobalFree(h)
                return False
            return True
        finally:
            self.u.CloseClipboard()

    def get_clipboard(self):
        if not self._open_clipboard():
            return None
        try:
            h = self.u.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return None
            p = self.k.GlobalLock(h)
            if not p:
                return None
            try:
                return ctypes.wstring_at(p)
            finally:
                self.k.GlobalUnlock(h)
        finally:
            self.u.CloseClipboard()

    # state of the computer
    def frontmost(self):
        hwnd = self.u.GetForegroundWindow()
        if not hwnd:
            return None, ""
        n = self.u.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        self.u.GetWindowTextW(hwnd, buf, n + 1)
        return int(hwnd), buf.value or "the active window"

    def is_own(self, key):
        pid = wintypes.DWORD(0)
        self.u.GetWindowThreadProcessId(key, ctypes.byref(pid))
        return pid.value == os.getpid()

    def _down(self, vk):
        return bool(self.u.GetAsyncKeyState(vk) & 0x8000)

    def esc_down(self):
        return self._down(VK_ESCAPE)

    def held_modifier(self):
        if time.monotonic() - self.last_injection < 0.15:
            return None
        for vk, name in ((VK_CONTROL, "Ctrl"), (VK_MENU, "Alt"), (VK_SHIFT, "Shift"),
                         (VK_LWIN, "Windows"), (VK_RWIN, "Windows")):
            if self._down(vk):
                return name
        return None

    def caps_lock_on(self):
        return bool(self.u.GetKeyState(VK_CAPITAL) & 1)

    def mouse_in_corner(self):
        pt = wintypes.POINT()
        self.u.GetCursorPos(ctypes.byref(pt))
        return -3 <= pt.x <= 3 and -3 <= pt.y <= 3

    def beep(self):
        self.u.MessageBeep(0xFFFFFFFF)

    # start shortcut: Ctrl+Alt+P, delivered to our window as WM_HOTKEY
    def install_hotkey(self, callback, hwnd=None):
        self.remove_hotkey()
        if not hwnd:
            return False
        if self.u.RegisterHotKey(hwnd, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x50):
            self.hotkey_hwnd = hwnd
            return True
        return False

    def remove_hotkey(self):
        if self.hotkey_hwnd:
            self.u.UnregisterHotKey(self.hotkey_hwnd, HOTKEY_ID)
            self.hotkey_hwnd = None

    def activate_self(self):
        pass

    def shutdown(self):
        self.remove_hotkey()
        self.winmm.timeEndPeriod(1)


def make_backend():
    return MacBackend() if IS_MAC else WinBackend()


# ---------------------------------------------------------------------------
# The job runner (timer-driven, runs on the GUI thread)
# ---------------------------------------------------------------------------

class Job:
    """blocks: for paste mode a list of chunk lists; for type mode a list of strings."""

    def __init__(self, mode, blocks, settings, label, test=False):
        self.mode = mode
        self.blocks = blocks
        self.s = settings
        self.label = label
        self.test = test
        self.bi = 0       # current block
        self.ui = 0       # position inside the block (chunk or character)
        self.done = 0     # units sent so far
        self.total = sum(len(b) for b in blocks)
        self.file_sha = None   # "Type into a file": SHA-256 the file should have
        self.file_name = None

    @property
    def nblocks(self):
        return len(self.blocks)

    @property
    def split(self):
        return self.s["split"] != "none" and self.nblocks > 1

    def finished(self):
        return self.bi >= self.nblocks

    def where(self):
        """Human description of the current position."""
        if self.finished():
            return "at the end"
        prefix = f"in block {self.bi + 1} of {self.nblocks}, " if self.split else ""
        block = self.blocks[self.bi]
        if self.mode == "paste":
            return f"{prefix}after chunk {self.ui} of {len(block)}"
        done = block[:self.ui]
        line = done.count("\n") + 1
        col = self.ui - (done.rfind("\n") + 1) + 1
        return f"{prefix}at line {line}, column {col}"


class Runner(QObject):
    progress = Signal(int, int)
    done = Signal(str, str)   # kind: done / block / paused / stopped / error ; message

    def __init__(self, backend):
        super().__init__()
        self.b = backend
        self.job = None
        self.target = None
        self.saved_clip = None
        self.running = False
        self._stop_req = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._step)
        self.phase = None

    def _first_phase(self):
        return "copy" if self.job.mode == "paste" else "type"

    def start(self, job, target):
        self.job, self.target = job, target
        self._stop_req = False
        self.running = True
        self.saved_clip = None
        if job.mode == "paste" and job.s["restore_clipboard"]:
            try:
                self.saved_clip = self.b.get_clipboard()
            except Exception:
                self.saved_clip = None
        self.phase = self._first_phase()
        if not job.finished() and job.ui >= len(job.blocks[job.bi]):
            self._block_done()  # paused after the last key of a block: only the ending is left
            return
        self._later(0)

    def stop(self, msg="Stopped."):
        if self.running:
            self._stop_req = True
            self.timer.stop()
            self._finish("stopped", msg)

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
            key, _ = self.b.frontmost()
            if key != self.target:
                return "paused", "Paused: you switched to another window."
        return None

    def _step(self):
        if not self.running:
            return
        job, s = self.job, self.job.s
        try:
            problem = self._safety()
            if problem:
                self._finish(*problem)
                return
            if self.phase == "type":
                block = job.blocks[job.bi]
                ch = block[job.ui]
                if s.get("fix_indent") and self._at_line_start():
                    # The editor has just indented this new line by itself. Shift+Home selects
                    # that indentation, so the next key (the line's own first key) replaces it.
                    self.b.select_line_start(s["hold_ms"] / 1000.0)
                    time.sleep(min(0.2, max(0.01, s["char_delay_ms"] / 1000.0)))
                self.b.type_char(ch, s["hold_ms"] / 1000.0)
                job.ui += 1
                job.done += 1
                if ch == "\n" or job.done % 5 == 0 or job.ui >= len(block):
                    self.progress.emit(job.done, job.total)
                if job.ui >= len(block):
                    self._block_done()
                    return
                extra = s["newline_ms"] if ch == "\n" else 0
                self._later((s["char_delay_ms"] + extra) / 1000.0)
            elif self.phase == "copy":
                if not self.b.set_clipboard(job.blocks[job.bi][job.ui]):
                    self._finish("error", "Could not put the text on the clipboard.")
                    return
                self.phase = "paste_key"
                self._later(s["clip_wait_s"])
            elif self.phase == "paste_key":
                self.b.paste()
                job.ui += 1
                job.done += 1
                self.progress.emit(job.done, job.total)
                if job.ui >= len(job.blocks[job.bi]):
                    self._block_done()
                    return
                self.phase = "copy"
                self._later(0.2 + s["chunk_pause_s"])
            elif self.phase == "tidy_end":
                # The block ended with Enter, and the editor indented the new, empty line.
                self.b.clear_line_start(s["hold_ms"] / 1000.0)
                self._block_done(tidied=True)
            elif self.phase == "clean_end":
                self.b.delete_to_end(s["hold_ms"] / 1000.0)
                self._block_done(tidied=True, cleaned=True)
            elif self.phase == "block_enter":
                self.b.shift_enter()
                self._next_block()
            elif self.phase == "final_enter":
                self.b.shift_enter()
                self._finish("done", "Finished, and pressed Shift+Enter.")
        except Exception as exc:
            self._finish("error", f"{type(exc).__name__}: {exc}")

    def _at_line_start(self):
        """True when the key about to be typed follows an Enter that this run typed."""
        job = self.job
        if job.ui > 0:
            return job.blocks[job.bi][job.ui - 1] == "\n"
        return job.bi > 0 and job.blocks[job.bi - 1].endswith("\n")

    def _block_done(self, tidied=False, cleaned=False):
        job, s = self.job, self.job.s
        if job.mode == "type" and not tidied and s.get("fix_indent") \
                and job.blocks[job.bi].endswith("\n"):
            self.phase = "tidy_end"
            self._later((s["char_delay_ms"] + s["newline_ms"]) / 1000.0)
            return
        if job.mode == "type" and s.get("clean_end") and not cleaned:
            self.phase = "clean_end"
            self._later(0.3)
            return
        if self.job.split and self.job.s["enter_each_block"]:
            self.phase = "block_enter"
            self._later(0.6)
        else:
            self._next_block()

    def _next_block(self):
        job, s = self.job, self.job.s
        job.bi += 1
        job.ui = 0
        if job.finished():
            if s["shift_enter"] and not (job.split and s["enter_each_block"]):
                self.phase = "final_enter"
                self._later(0.6)
            else:
                self._finish("done", "Finished.")
        elif job.split and s["step_mode"]:
            self._finish("block", f"Block {job.bi} of {job.nblocks} sent.")
        else:
            self.phase = self._first_phase()
            self._later(max(0.2, s["block_pause_s"]) if job.split else 0.2)

    def _finish(self, kind, msg):
        self.running = False
        self.timer.stop()
        try:
            self.b.release_modifiers()
        except Exception:
            pass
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


def code_font(point_size=None):
    families = set(QFontDatabase.families())
    for name in ("SF Mono", "Menlo", "Cascadia Mono", "Consolas", "DejaVu Sans Mono"):
        if name in families:
            f = QFont(name)
            break
    else:
        f = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    f.setPointSizeF(point_size or (13 if IS_MAC else 10))
    return f


class CodeEditor(QPlainTextEdit):
    fileDropped = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("editor")
        self.setAcceptDrops(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.set_code_font(code_font())
        self.setPlaceholderText(
            "Drop a code file here, paste your code, or type a file path above and press Load.")

    def keyPressEvent(self, e):
        # Tab types a tab character in the code; Ctrl+Tab moves on to the next control, so
        # people who use only the keyboard are not trapped here (WCAG 2.1.2).
        if e.key() in (Qt.Key_Tab, Qt.Key_Backtab) and e.modifiers() & Qt.ControlModifier:
            forward = not (e.key() == Qt.Key_Backtab or e.modifiers() & Qt.ShiftModifier)
            QWidget.focusNextPrevChild(self, forward)  # the text box itself refuses while editable
            return
        super().keyPressEvent(e)

    def set_code_font(self, font):
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)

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
    lay.setContentsMargins(16, 14, 16, 16)
    lay.setSpacing(10)
    return f, lay


def section(text):
    lab = QLabel(text)
    lab.setObjectName("section")
    return lab


def hint(text):
    lab = QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    return lab


# ---------------------------------------------------------------------------
# Look: icons, colours and the style sheet (see docs/DESIGN.md)
# ---------------------------------------------------------------------------

# Icons from Lucide (https://lucide.dev), ISC License,
# Copyright (c) 2026 Lucide Icons and Contributors. See THIRD_PARTY_NOTICES.md.
ICONS = {
    'play': '<path d="M5 5a2 2 0 0 1 3.008-1.728l11.997 6.998a2 2 0 0 1 .003 3.458l-12 7A2 2 0 0 1 5 19z"/>',
    'square': '<rect width="18" height="18" x="3" y="3" rx="2"/>',
    'rotate-ccw': '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/> <path d="M3 3v5h5"/>',
    'clipboard-paste': '<path d="M12 14h8"/> <path d="M16 4h2a2 2 0 012 2v2.37"/> <path d="m17 17 3-3-3-3"/> <path d="M8 4H6a2 2 0 00-2 2v14a2 2 0 002 2h12a2 2 0 002-2v-.37"/> <rect x="8" y="2" width="8" height="4" rx="1"/>',
    'keyboard': '<path d="M10 8h.01"/> <path d="M12 12h.01"/> <path d="M14 8h.01"/> <path d="M16 12h.01"/> <path d="M18 8h.01"/> <path d="M6 8h.01"/> <path d="M7 16h10"/> <path d="M8 12h.01"/> <rect width="20" height="16" x="2" y="4" rx="2"/>',
    'folder-open': '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>',
    'refresh-cw': '<path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/> <path d="M21 3v5h-5"/> <path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/> <path d="M8 16H3v5"/>',
    'history': '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/> <path d="M3 3v5h5"/> <path d="M12 7v5l4 2"/>',
    'bookmark': '<path d="M17 3a2 2 0 0 1 2 2v15a1 1 0 0 1-1.496.868l-4.512-2.578a2 2 0 0 0-1.984 0l-4.512 2.578A1 1 0 0 1 5 20V5a2 2 0 0 1 2-2z"/>',
    'info': '<circle cx="12" cy="12" r="10"/> <path d="M12 16v-4"/> <path d="M12 8h.01"/>',
    'chevron-down': '<path d="m6 9 6 6 6-6"/>',
    'chevron-up': '<path d="m18 15-6-6-6 6"/>',
    'file-text': '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z"/> <path d="M14 2v5a1 1 0 0 0 1 1h5"/> <path d="M10 9H8"/> <path d="M16 13H8"/> <path d="M16 17H8"/>',
    'circle-check': '<circle cx="12" cy="12" r="10"/> <path d="m9 12 2 2 4-4"/>',
    'circle-pause': '<circle cx="12" cy="12" r="10"/> <line x1="10" x2="10" y1="15" y2="9"/> <line x1="14" x2="14" y1="15" y2="9"/>',
    'triangle-alert': '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/> <path d="M12 9v4"/> <path d="M12 17h.01"/>',
    'circle-play': '<path d="M9 9.003a1 1 0 0 1 1.517-.859l4.997 2.997a1 1 0 0 1 0 1.718l-4.997 2.997A1 1 0 0 1 9 14.996z"/> <circle cx="12" cy="12" r="10"/>',
    'sun-moon': '<path d="M12 2v2"/> <path d="M14.837 16.385a6 6 0 1 1-7.223-7.222c.624-.147.97.66.715 1.248a4 4 0 0 0 5.26 5.259c.589-.255 1.396.09 1.248.715"/> <path d="M16 12a4 4 0 0 0-4-4"/> <path d="m19 5-1.256 1.256"/> <path d="M20 12h2"/>',
    'check': '<path d="M20 6 9 17l-5-5"/>',
    'x': '<path d="M18 6 6 18"/> <path d="m6 6 12 12"/>',
}

APPEARANCES = [("system", "Match system"), ("light", "Light"), ("dark", "Dark")]

# Neutral colours per colour scheme. The accent is added by make_tokens().
BASE_TOKENS = {
    "light": dict(
        bg_mac="#F2F2F5", bg_win="#F3F3F3", surface="#FFFFFF", field="#FFFFFF",
        sunken="#F4F4F7", hover="#EBECEF", pressed="#E1E3E7", text="#1C1F24",
        muted="#585E69", line="#DCDEE3", line_strong="#8B919B", editor="#FFFFFF",
        disabled="#9AA0A8", scroll="#C2C6CD", success="#1C7A3A", warning="#8F5200",
        danger="#B8322A", danger_fill="#B8322A"),
    "dark": dict(
        bg_mac="#1E1E21", bg_win="#202020", surface="#29292D", field="#202023",
        sunken="#242427", hover="#34343A", pressed="#3E3E45", text="#EDEDF0",
        muted="#A8ACB5", line="#3B3C41", line_strong="#7C808A", editor="#1C1C1F",
        disabled="#6E727A", scroll="#56585F", success="#5CC27C", warning="#E4A84A",
        danger="#F27A6F", danger_fill="#C4372E"),
}
FALLBACK_ACCENT = "#2F5BD3"

# Shape and size per platform: macOS controls are a little smaller and rounder.
METRICS = {
    "mac": dict(r_ctrl=7, r_panel=10, pad_v=6, pad_h=10, ctrl_h=18, check=16),
    "windows": dict(r_ctrl=5, r_panel=8, pad_v=6, pad_h=12, ctrl_h=18, check=16),
}


def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _hex(rgb):
    return "#" + "".join(f"{max(0, min(255, round(v))):02X}" for v in rgb)


def mix(a, b, t):
    """Blends colour a towards colour b by t (0 = a, 1 = b)."""
    ra, rb = _rgb(a), _rgb(b)
    return _hex([x + (y - x) * t for x, y in zip(ra, rb)])


def luminance(h):
    out = []
    for v in _rgb(h):
        v /= 255
        out.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def fit_contrast(color, against, target, toward):
    """Moves a colour towards black or white until it reaches the contrast target."""
    c = color
    for _ in range(40):
        if contrast(c, against) >= target:
            break
        c = mix(c, toward, 0.06)
    return c


def make_tokens(scheme, accent=None, look=None):
    look = look or ("mac" if IS_MAC else "windows")
    t = dict(BASE_TOKENS[scheme])
    t["scheme"] = scheme
    t["bg"] = t["bg_mac"] if look == "mac" else t["bg_win"]
    base = accent or FALLBACK_ACCENT
    # Filled buttons carry white text, so the fill must reach 4.5:1 against white.
    fill = fit_contrast(base, "#FFFFFF", 4.5, "#000000")
    if scheme == "light":
        text_acc = fit_contrast(fill, t["surface"], 4.5, "#000000")
        soft = mix(fill, t["surface"], 0.88)
    else:
        text_acc = fit_contrast(base, t["surface"], 4.5, "#FFFFFF")
        soft = mix(fill, t["surface"], 0.78)
    # selected tabs, method and menu items put accent text on the soft accent background
    toward = "#000000" if scheme == "light" else "#FFFFFF"
    text_acc = fit_contrast(text_acc, soft, 4.5, toward)
    t.update(accent=fill, accent_text=text_acc, accent_soft=soft,
             accent_hover=mix(fill, "#000000", 0.12), focus=text_acc,
             success_soft=mix(t["success"], t["surface"], 0.88 if scheme == "light" else 0.8),
             warning_soft=mix(t["warning"], t["surface"], 0.88 if scheme == "light" else 0.8))
    t.update(METRICS[look])
    return t


def font_sizes(app_font):
    """Text sizes in points, relative to the system font so system text settings carry over."""
    base = app_font.pointSizeF()
    if base <= 0:
        base = 13.0 if IS_MAC else 10.5
    if IS_WIN and base < 10:
        base = base * 10.5 / 9  # Windows 11 body text is 14 px (10.5 pt); the classic default is 9 pt
    return dict(body=round(base, 1), small=round(base * 0.92, 1), section=round(base * 1.08, 1),
                title=round(base * 1.55, 1), primary=round(base * 1.08, 1))


def svg_icon_pixmap(name, color, size=16, filled=False, dpr=2.0, gap=0):
    fill = color if filled else "none"
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
           f'fill="{fill}" stroke="{color}" stroke-width="2" stroke-linecap="round" '
           f'stroke-linejoin="round">{ICONS[name]}</svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    px = int(round(size * dpr))
    pm = QPixmap(px + int(round(gap * dpr)), px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    renderer.render(p, QRectF(0, 0, px, px))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def make_icon(name, color, on_color=None, disabled=None, size=16, filled=False, gap=0):
    icon = QIcon()
    icon.addPixmap(svg_icon_pixmap(name, color, size, filled, gap=gap), QIcon.Normal, QIcon.Off)
    icon.addPixmap(svg_icon_pixmap(name, on_color or color, size, filled, gap=gap),
                   QIcon.Normal, QIcon.On)
    if disabled:
        for state in (QIcon.Off, QIcon.On):
            icon.addPixmap(svg_icon_pixmap(name, disabled, size, filled, gap=gap), QIcon.Disabled, state)
    return icon


def logo_pixmap(t, size=44, dpr=2.0):
    """The app mark: one keycap-like rounded square in the accent colour with a keyboard icon."""
    px = int(round(size * dpr))
    pm = QPixmap(px, px)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(t["accent"]))
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.24, size * 0.24)
    glyph = size * 0.58
    inner = svg_icon_pixmap("keyboard", "#FFFFFF", glyph, dpr=dpr)
    off = (size - glyph) / 2
    p.drawPixmap(QRectF(off, off, glyph, glyph), inner, QRectF(inner.rect()))
    p.end()
    return pm


_IMG_DIR = None


def theme_images(t):
    """Small images the style sheet refers to (Qt style sheets need image files)."""
    global _IMG_DIR
    if _IMG_DIR is None:
        import tempfile
        _IMG_DIR = tempfile.mkdtemp(prefix="remotetyper-")
    paths = {}
    for key, name, color, size in (("up", "chevron-up", t["muted"], 12),
                                   ("down", "chevron-down", t["muted"], 12),
                                   ("down_dis", "chevron-down", t["disabled"], 12),
                                   ("check", "check", "#FFFFFF", 14)):
        path = os.path.join(_IMG_DIR, f"{key}-{color.lstrip('#')}.png")
        if not os.path.exists(path):
            svg_icon_pixmap(name, color, size).save(path)
        paths[key] = path.replace("\\", "/")
    return paths


def build_style(t, f, img):
    """The whole style sheet, built from the colour tokens (t), font sizes (f) and images."""
    rc, rp, pv, ph, ch = t["r_ctrl"], t["r_panel"], t["pad_v"], t["pad_h"], t["ctrl_h"]
    return f"""
QWidget {{ font-size: {f['body']}pt; color: {t['text']}; }}
#window, #page, #scroll {{ background: {t['bg']}; border: none; }}
#card {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: {rp}px; }}
#actionbar {{ background: {t['surface']}; border-top: 1px solid {t['line']}; }}
#title {{ font-size: {f['title']}pt; font-weight: 600; }}
#subtitle {{ color: {t['muted']}; }}
#section {{ font-size: {f['section']}pt; font-weight: 600; }}
#hint, #footer, #stats {{ color: {t['muted']}; font-size: {f['small']}pt; }}
#status {{ color: {t['text']}; font-weight: 600; }}
#status[kind="busy"] {{ color: {t['accent_text']}; }}
#status[kind="success"] {{ color: {t['success']}; }}
#status[kind="paused"], #status[kind="warning"] {{ color: {t['warning']}; }}
#warn {{ color: {t['warning']}; font-size: {f['small']}pt; }}
#hash {{ font-family: monospace; font-size: {f['small']}pt; }}
#status[kind="error"] {{ color: {t['danger']}; }}
QToolTip {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['line']};
            padding: 4px 6px; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {t['field']}; border: 1px solid {t['line_strong']}; border-radius: {rc}px;
    padding: {pv}px {ph - 2}px; min-height: {ch}px; selection-background-color: {t['accent']};
    selection-color: #FFFFFF; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border: 2px solid {t['focus']}; padding: {pv - 1}px {ph - 3}px; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    color: {t['disabled']}; border-color: {t['line']}; background: {t['sunken']}; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 26px; }}
QSpinBox:focus, QDoubleSpinBox:focus {{ padding-right: 25px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border;
    subcontrol-position: top right; width: 24px; border: none; background: transparent; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border;
    subcontrol-position: bottom right; width: 24px; border: none; background: transparent; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {t['hover']}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url({img['up']}); width: 12px; height: 12px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url({img['down']}); width: 12px; height: 12px; }}
QComboBox {{ padding-right: 26px; }}
QComboBox:focus {{ padding-right: 25px; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({img['down']}); width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: url({img['down_dis']}); }}
QComboBox QAbstractItemView {{ background: {t['surface']}; color: {t['text']};
    border: 1px solid {t['line']}; selection-background-color: {t['accent_soft']};
    selection-color: {t['accent_text']}; outline: none; padding: 4px; }}

#editor {{ background: {t['editor']}; color: {t['text']}; border: 1px solid {t['line_strong']};
           border-radius: {rc + 1}px; padding: 8px; selection-background-color: {t['accent']};
           selection-color: #FFFFFF; }}
#editor:focus {{ border: 2px solid {t['focus']}; padding: 7px; }}
#editor[dragging="true"] {{ border: 2px dashed {t['focus']}; padding: 7px;
                            background: {t['accent_soft']}; }}

QPushButton, QToolButton {{ background: {t['surface']}; border: 1px solid {t['line_strong']};
    border-radius: {rc}px; padding: {pv}px {ph}px; min-height: {ch}px; font-weight: 500; }}
QPushButton:hover, QToolButton:hover {{ background: {t['hover']}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {t['pressed']}; }}
QPushButton:focus, QToolButton:focus {{ border: 2px solid {t['focus']}; padding: {pv - 1}px {ph - 1}px; }}
QPushButton:disabled, QToolButton:disabled {{ color: {t['disabled']}; border-color: {t['line']};
    background: transparent; }}
#menuBtn {{ padding-right: 24px; }}
#menuBtn:focus {{ padding-right: 23px; }}
QToolButton::menu-indicator {{ image: url({img['down']}); subcontrol-origin: padding;
    subcontrol-position: right center; right: 6px; width: 12px; height: 12px;
    border: none; background: transparent; }}
QToolButton::menu-button {{ border: none; background: transparent; width: 0px; }}
#flat {{ background: transparent; border: 1px solid transparent; padding: 4px; min-height: 0px; }}
#flat:hover {{ background: {t['hover']}; }}
#flat:focus {{ border: 2px solid {t['focus']}; padding: 3px; }}
#flat::menu-indicator {{ image: none; width: 0px; }}
#quiet {{ background: transparent; border: 1px solid transparent; color: {t['muted']}; }}
#quiet:hover {{ background: {t['hover']}; color: {t['text']}; }}
#quiet:focus {{ border: 2px solid {t['focus']}; }}
#quiet:disabled {{ background: transparent; border-color: transparent; color: {t['disabled']}; }}
#primary {{ background: {t['accent']}; color: #FFFFFF; border: 1px solid {t['accent']};
            border-radius: {rc + 1}px; font-size: {f['primary']}pt; font-weight: 600;
            padding: {pv + 4}px 22px; }}
#primary:hover {{ background: {t['accent_hover']}; }}
#primary:focus {{ border: 2px solid {t['text']}; padding: {pv + 3}px 21px; }}
#primary:disabled {{ background: {t['sunken']}; color: {t['muted']}; border: 1px solid {t['line']}; }}
#danger {{ color: {t['danger']}; padding: {pv + 4}px 16px; border-radius: {rc + 1}px; }}
#danger:focus {{ padding: {pv + 3}px 15px; }}
#danger[active="true"] {{ background: {t['danger_fill']}; color: #FFFFFF; border: 1px solid {t['danger_fill']};
                          font-weight: 600; }}
#danger[active="true"]:hover {{ background: {mix(t['danger_fill'], '#000000', 0.12)}; }}
#danger[active="true"]:focus {{ border: 2px solid {t['text']}; }}
#danger:disabled {{ color: {t['disabled']}; background: transparent; border: 1px solid {t['line']}; }}
#secondary {{ padding: {pv + 4}px 16px; border-radius: {rc + 1}px; }}
#secondary:focus {{ padding: {pv + 3}px 15px; }}

QCheckBox {{ spacing: 8px; border: 2px solid transparent; border-radius: {rc}px; padding: 1px 4px 1px 2px; }}
QCheckBox:focus {{ border-color: {t['focus']}; }}
QCheckBox::indicator {{ width: {t['check']}px; height: {t['check']}px; border-radius: 4px;
    border: 1px solid {t['line_strong']}; background: {t['field']}; }}
QCheckBox::indicator:hover {{ border-color: {t['accent_text']}; }}
QCheckBox::indicator:checked {{ background: {t['accent']}; border: 1px solid {t['accent']};
    image: url({img['check']}); }}
QCheckBox:disabled {{ color: {t['disabled']}; }}
QCheckBox::indicator:disabled {{ background: {t['sunken']}; border-color: {t['line']}; }}
QCheckBox::indicator:checked:disabled {{ background: {t['disabled']}; border-color: {t['disabled']}; }}

#segWrap {{ background: {t['sunken']}; border: 1px solid {t['line']}; border-radius: {rc + 2}px; }}
#seg {{ background: transparent; border: 1px solid transparent; border-radius: {rc}px;
        padding: {pv + 3}px 14px; color: {t['muted']}; font-weight: 500; }}
#seg:hover {{ color: {t['text']}; }}
#seg:checked {{ background: {t['surface']}; color: {t['accent_text']}; border: 1px solid {t['line']};
                font-weight: 600; }}
#seg:focus {{ border: 2px solid {t['focus']}; padding: {pv + 2}px 13px; }}

QTabWidget::pane {{ border: none; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {t['muted']}; padding: 5px 12px; margin-right: 4px;
                border: 1px solid transparent; border-radius: {rc}px; font-weight: 500; }}
QTabBar::tab:selected {{ background: {t['accent_soft']}; color: {t['accent_text']}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ color: {t['text']}; background: {t['hover']}; }}
QTabBar:focus {{ outline: none; }}
QTabBar::tab:selected:focus {{ border: 2px solid {t['focus']}; padding: 4px 11px; }}

QProgressBar {{ background: {t['sunken']}; border: 1px solid {t['line']}; border-radius: 3px; }}
QProgressBar::chunk {{ background: {t['accent']}; border-radius: 3px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: {t['scroll']};
    border-radius: 3px; min-height: 28px; min-width: 28px; }}
QScrollBar::handle:hover {{ background: {t['muted']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0px; height: 0px; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

#banner {{ background: {t['warning_soft']}; border: 1px solid {mix(t['warning'], t['surface'], 0.6)};
           border-radius: {rp}px; }}
#chipOk, #chipWarn {{ border-radius: 10px; padding: 3px 10px; font-weight: 600; font-size: {f['small']}pt; }}
#chipOk {{ color: {t['success']}; background: {t['success_soft']}; }}
#chipWarn {{ color: {t['warning']}; background: {t['warning_soft']}; }}
#testline {{ font-family: monospace; background: {t['sunken']}; border: 1px dashed {t['line_strong']};
             border-radius: {rc}px; padding: 6px; }}
QMenu {{ background: {t['surface']}; border: 1px solid {t['line']}; padding: 4px; }}
QMenu::item {{ padding: 5px 20px 5px 12px; border-radius: {rc - 1}px; }}
QMenu::item:selected {{ background: {t['accent_soft']}; color: {t['accent_text']}; }}
QMenu::item:disabled {{ color: {t['disabled']}; }}
QMenu::separator {{ height: 1px; background: {t['line']}; margin: 4px 6px; }}
QMenu::indicator {{ width: 14px; height: 14px; }}
QMessageBox, QInputDialog {{ background: {t['surface']}; }}
"""


def build_palette(t):
    pal = QPalette()
    roles = {
        QPalette.Window: t["bg"], QPalette.WindowText: t["text"], QPalette.Base: t["field"],
        QPalette.AlternateBase: t["sunken"], QPalette.Text: t["text"], QPalette.Button: t["surface"],
        QPalette.ButtonText: t["text"], QPalette.Highlight: t["accent"],
        QPalette.HighlightedText: "#FFFFFF", QPalette.PlaceholderText: t["muted"],
        QPalette.ToolTipBase: t["surface"], QPalette.ToolTipText: t["text"],
        QPalette.Link: t["accent_text"], QPalette.BrightText: "#FFFFFF",
        QPalette.Light: t["surface"], QPalette.Midlight: t["line"], QPalette.Mid: t["line"],
        QPalette.Dark: t["line_strong"], QPalette.Shadow: t["line_strong"],
    }
    if hasattr(QPalette, "Accent"):
        roles[QPalette.Accent] = t["accent"]
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(t["disabled"]))
    return pal


def system_accent(app):
    """The accent colour chosen in the system settings, if Qt can read it (Qt 6.6 and later)."""
    try:
        c = app.palette().color(QPalette.Accent)
    except AttributeError:
        return None
    # #308CC6 is Qt's built-in default, i.e. the system did not provide an accent
    if not c.isValid() or c.name().lower() == "#308cc6":
        return None
    return c.name()


class ThemeManager(QObject):
    """Applies the light or dark look, following the system unless the user picks one."""
    changed = Signal()
    _instance = None

    def __init__(self, app, accent=None):
        super().__init__(app)
        self.app = app
        self.accent = accent
        self.mode = "system"
        self.tokens = None
        self.fonts = font_sizes(app.font())
        hints = app.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(self._system_changed)
        ThemeManager._instance = self

    @classmethod
    def get(cls, app=None):
        if cls._instance is None:
            app = app or QApplication.instance()
            cls(app, system_accent(app))
        return cls._instance

    def system_scheme(self):
        try:
            dark = self.app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        except AttributeError:
            dark = False
        return "dark" if dark else "light"

    def set_mode(self, mode):
        self.mode = mode if mode in ("system", "light", "dark") else "system"
        self.apply()

    def _tell_platform(self, scheme):
        """Lets the title bar and native dialogs match (Qt 6.8 and later)."""
        hints = self.app.styleHints()
        try:
            if scheme is None:
                if hasattr(hints, "unsetColorScheme"):
                    hints.unsetColorScheme()
            elif hasattr(hints, "setColorScheme"):
                hints.setColorScheme(Qt.ColorScheme.Dark if scheme == "dark" else Qt.ColorScheme.Light)
        except Exception:
            pass

    def apply(self):
        if self.mode == "system":
            self._tell_platform(None)
            scheme = self.system_scheme()
        else:
            scheme = self.mode
            self._tell_platform(scheme)
        self.tokens = make_tokens(scheme, self.accent)
        self.app.setPalette(build_palette(self.tokens))
        self.app.setStyleSheet(build_style(self.tokens, self.fonts, theme_images(self.tokens)))
        self.changed.emit()

    def _system_changed(self, *_):
        if self.mode == "system" and self.tokens and self.system_scheme() != self.tokens["scheme"]:
            self.apply()


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):

    def __init__(self, backend, theme=None):
        super().__init__()
        self.b = backend
        self.runner = Runner(backend)
        self.runner.progress.connect(self.on_progress)
        self.runner.done.connect(self.on_done)
        self.qs = QSettings(ORG, "RemoteTyper")
        self.job = None
        self.loaded_path = None
        self.loaded_text = None
        self.loaded_mtime = None
        self.countdown_left = 0
        self.count_timer = QTimer(self)
        self.count_timer.timeout.connect(self._tick)
        self.wait_timer = QTimer(self)
        self.wait_timer.timeout.connect(self._wait_for_release)
        self._wait_started = 0.0
        self._settings_for_run = None
        self._applying_preset = False
        self._hotkey_on = False
        self._icon_slots = []
        self._status_kind = "info"
        self._source_kind = None
        self._shown_once = False
        self._closing = False

        self.theme = theme or ThemeManager.get()
        mode = self.qs.value("appearance", "system", str)
        self.theme.mode = mode if mode in ("system", "light", "dark") else "system"
        self.theme.apply()
        self.theme.changed.connect(self._retint)

        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(640, 480)
        self.setAcceptDrops(True)
        self._build()
        self.resize(self.default_size())
        self._load_settings()
        self.refresh_access()
        self.access_timer = QTimer(self)
        self.access_timer.timeout.connect(self.refresh_access)
        if IS_MAC:
            self.access_timer.start(3000)
        self.visible_timer = QTimer(self)
        self.visible_timer.timeout.connect(self._keep_visible)
        self.visible_timer.start(1000)
        self.update_stats()
        last = self.qs.value("last_path", "", str)
        if last and os.path.isfile(last):
            self.load_file(last, quiet=True)

    # ---- icons that follow the theme -------------------------------------------
    def _icon(self, widget, name, color="muted", on_color=None, size=16, filled=False):
        """Registers an icon so it is redrawn in the right colours when the theme changes."""
        self._icon_slots.append((widget, name, color, on_color, size, filled))
        self._paint_icon(widget, name, color, on_color, size, filled)

    def _paint_icon(self, widget, name, color, on_color, size, filled):
        t = self.theme.tokens
        c = t.get(color, color)
        oc = t.get(on_color, on_color) if on_color else None
        if isinstance(widget, QLabel):
            widget.setPixmap(svg_icon_pixmap(name, c, size, filled))
        else:
            gap = 6 if widget.text() else 0
            widget.setIcon(make_icon(name, c, oc, t["disabled"], size, filled, gap))
            widget.setIconSize(QSize(size + gap, size))

    def _retint(self):
        for slot in self._icon_slots:
            self._paint_icon(*slot)
        t = self.theme.tokens
        self.logo.setPixmap(logo_pixmap(t))
        self.editor.set_code_font(code_font(self.theme.fonts["body"]))
        self._paint_status_icon()
        self._paint_stop()
        if self._source_kind:
            self._set_source(self._source_kind, self.file_label.text())
        for act in self.appearance_actions:
            act.setChecked(act.data() == self.theme.mode)

    # ---- layout ------------------------------------------------------------
    def _build(self):
        window = QWidget()
        window.setObjectName("window")
        wl = QVBoxLayout(window)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(0)
        self.setCentralWidget(window)

        root = QWidget()
        root.setObjectName("page")
        scroll = QScrollArea()
        scroll.setObjectName("scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(root)
        self.scroll = scroll
        wl.addWidget(scroll, 1)
        self.content = root  # scrolls on small screens instead of squeezing
        outer = QVBoxLayout(root)
        outer.setContentsMargins(20, 14, 20, 14)
        outer.setSpacing(12)

        outer.addLayout(self._build_header())

        # accessibility banner (macOS)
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
        self.banner.setVisible(False)
        outer.addWidget(self.banner)

        outer.addWidget(self._build_code_card(), 1)

        self.settings_row = QBoxLayout(QBoxLayout.LeftToRight)
        self.settings_row.setSpacing(12)
        self.method_card = self._build_method_card()
        self.options_card = self._build_options_card()
        self.settings_row.addWidget(self.method_card, 3)
        self.settings_row.addWidget(self.options_card, 2)
        outer.addLayout(self.settings_row)

        self.action_bar = self._build_action_bar()
        wl.addWidget(self.action_bar)

        speed_widgets = (self.chunk_lines, self.clip_wait, self.chunk_pause, self.char_delay,
                         self.hold, self.newline_extra)
        for w in speed_widgets:
            w.valueChanged.connect(self.on_speed_edited)
        for w in (self.block_pause,):
            w.valueChanged.connect(self.update_stats)
        for w in (self.tabs_spaces, self.strip_indent, self.smart_quotes):
            w.toggled.connect(self.update_stats)
        for w in (self.strip_indent, self.fix_indent):
            w.toggled.connect(self.on_exact_changed)
        self.to_file.toggled.connect(self.on_file_target_changed)
        self.file_name.textChanged.connect(self.on_file_target_changed)
        # Buttons and boxes take focus from the keyboard (Tab), not from a mouse click,
        # so the focus ring only appears for people who navigate with the keyboard.
        for w in window.findChildren(QAbstractButton):
            w.setFocusPolicy(Qt.TabFocus)
        self.tabs.tabBar().setFocusPolicy(Qt.TabFocus)
        self.on_exact_changed()
        self._steady_layout()
        self.on_mode_changed()
        self.on_split_changed()
        self.set_running(False)
        self._retint()

    def _steady_layout(self):
        """Keeps the layout still when switching tabs or methods."""
        pages = [self.tabs.widget(i) for i in range(self.tabs.count())]
        tallest = max(p.sizeHint().height() for p in pages)
        self.tabs.setMinimumHeight(tallest + self.tabs.tabBar().sizeHint().height() + 4)
        # wide enough for all tab titles, so that none hides behind scroll arrows
        self.tabs.setMinimumWidth(self.tabs.tabBar().sizeHint().width() + 4)
        grids = [self.stack.widget(i).layout() for i in range(self.stack.count())]
        for col in (0, 1, 2):
            width = 0
            for g in grids:
                for row in range(g.rowCount()):
                    item = g.itemAtPosition(row, col)
                    if item and item.widget() and g.getItemPosition(
                            g.indexOf(item.widget()))[3] == 1:
                        width = max(width, item.widget().sizeHint().width())
            for g in grids:
                g.setColumnMinimumWidth(col, width)

    def _build_header(self):
        head = QHBoxLayout()
        head.setSpacing(12)
        self.logo = QLabel()
        self.logo.setFixedSize(44, 44)
        self.logo.setAccessibleName(APP_NAME)
        head.addWidget(self.logo, 0, Qt.AlignTop)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        titles.addWidget(title)
        sub = QLabel("Sends your code to a remote desktop: pasted in chunks or typed key by key.")
        sub.setObjectName("subtitle")
        sub.setWordWrap(True)
        titles.addWidget(sub)
        head.addLayout(titles, 1)
        self.chip = QLabel()
        self.chip.setVisible(IS_MAC)
        head.addWidget(self.chip, 0, Qt.AlignTop)

        self.appearance_btn = QToolButton()
        self.appearance_btn.setObjectName("flat")
        self.appearance_btn.setToolTip("Appearance")
        self.appearance_btn.setAccessibleName("Appearance")
        self.appearance_btn.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self)
        group = QActionGroup(self)
        group.setExclusive(True)
        self.appearance_actions = []
        for key, label in APPEARANCES:
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setData(key)
            group.addAction(act)
            act.triggered.connect(lambda _=False, k=key: self.set_appearance(k))
            self.appearance_actions.append(act)
        self.appearance_btn.setMenu(menu)
        self._icon(self.appearance_btn, "sun-moon", "muted", size=18)
        head.addWidget(self.appearance_btn, 0, Qt.AlignTop)

        about = QToolButton()
        about.setObjectName("flat")
        about.setToolTip("About Remote Typer")
        about.setAccessibleName("About Remote Typer")
        about.clicked.connect(self.show_about)
        self._icon(about, "info", "muted", size=18)
        head.addWidget(about, 0, Qt.AlignTop)
        return head

    def _build_code_card(self):
        src, sl = card()
        top = QHBoxLayout()
        top.addWidget(section("Code"))
        top.addStretch()
        self.recent_btn = QToolButton()
        self.recent_btn.setObjectName("menuBtn")
        self.recent_btn.setText("Recent")
        self.recent_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.recent_btn.setPopupMode(QToolButton.InstantPopup)
        self.recent_menu = QMenu(self)
        self.recent_menu.aboutToShow.connect(self.fill_recent_menu)
        self.recent_btn.setMenu(self.recent_menu)
        self._icon(self.recent_btn, "history")
        self.snip_btn = QToolButton()
        self.snip_btn.setObjectName("menuBtn")
        self.snip_btn.setText("Snippets")
        self.snip_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.snip_btn.setPopupMode(QToolButton.InstantPopup)
        self.snip_menu = QMenu(self)
        self.snip_menu.aboutToShow.connect(self.fill_snippet_menu)
        self.snip_btn.setMenu(self.snip_menu)
        self._icon(self.snip_btn, "bookmark")
        top.addWidget(self.recent_btn)
        top.addWidget(self.snip_btn)
        sl.addLayout(top)

        prow = QHBoxLayout()
        prow.setSpacing(8)
        self.path_edit = PathEdit()
        self.path_edit.setAccessibleName("File path")
        example = (r"C:\Users\me\Documents\analysis.sas" if IS_WIN
                   else "~/Downloads/Code & Scripts/paste_material.py")
        self.path_edit.setPlaceholderText(f"File path, e.g. {example}")
        self.path_edit.returnPressed.connect(self.load_from_field)
        self.path_edit.fileDropped.connect(self.load_file)
        prow.addWidget(self.path_edit, 1)
        load = QPushButton("Load")
        load.clicked.connect(self.load_from_field)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        self._icon(browse, "folder-open")
        self.reload_btn = QPushButton("Reload")
        self.reload_btn.setToolTip("Load the file again from disk")
        self.reload_btn.clicked.connect(self.reload_file)
        self._icon(self.reload_btn, "refresh-cw")
        for btn in (load, browse, self.reload_btn):
            prow.addWidget(btn)
        sl.addLayout(prow)

        self.editor = CodeEditor()
        self.editor.setAccessibleName("Code to send")
        self.editor.setAccessibleDescription(
            "Tab types a tab character. Press Ctrl+Tab to move to the next control.")
        self.editor.setMinimumHeight(140)
        self.editor.fileDropped.connect(self.load_file)
        self.editor.textChanged.connect(self.on_text_changed)
        sl.addWidget(self.editor, 1)

        srow = QHBoxLayout()
        srow.setSpacing(8)
        self.stats = QLabel()
        self.stats.setObjectName("stats")
        self.stats.setWordWrap(True)
        srow.addWidget(self.stats, 1)
        self.file_icon = QLabel()
        self.file_icon.setFixedSize(16, 16)
        self.file_icon.setVisible(False)
        self.file_label = QLabel()
        self.file_label.setObjectName("hint")
        srow.addWidget(self.file_icon)
        srow.addWidget(self.file_label)
        self.clear_btn = clear = QPushButton("Clear")
        clear.setObjectName("quiet")
        clear.setToolTip("Remove all code from the box")
        clear.clicked.connect(self.clear_text)
        self._icon(clear, "x", size=14)
        srow.addWidget(clear)
        sl.addLayout(srow)
        return src

    def _build_method_card(self):
        mcard, ml = card()
        ml.addWidget(section("Method"))
        seg_wrap = QFrame()
        seg_wrap.setObjectName("segWrap")
        sw = QHBoxLayout(seg_wrap)
        sw.setContentsMargins(3, 3, 3, 3)
        sw.setSpacing(3)
        self.seg_paste = QPushButton("Paste in chunks")
        self.seg_type = QPushButton("Type key by key")
        self.mode_group = QButtonGroup(self)
        for i, (btn, icon) in enumerate(((self.seg_paste, "clipboard-paste"),
                                         (self.seg_type, "keyboard"))):
            btn.setObjectName("seg")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            self._icon(btn, icon, "muted", "accent_text")
            self.mode_group.addButton(btn, i)
            sw.addWidget(btn, 1)
        (self.seg_paste if IS_MAC else self.seg_type).setChecked(True)
        self.mode_group.idToggled.connect(self.on_mode_changed)
        ml.addWidget(seg_wrap)
        self.mode_hint = hint("")
        ml.addWidget(self.mode_hint)

        prow = QHBoxLayout()
        prow.addWidget(QLabel("Speed preset"))
        self.preset_combo = QComboBox()
        for name, _ in PRESETS:
            self.preset_combo.addItem(name)
        self.preset_combo.currentIndexChanged.connect(self.apply_preset)
        prow.addWidget(self.preset_combo)
        prow.addStretch()
        ml.addLayout(prow)

        self.stack = QStackedWidget()
        pw = QWidget()
        pg = QGridLayout(pw)
        pg.setContentsMargins(0, 4, 0, 0)
        pg.setHorizontalSpacing(12)
        pg.setVerticalSpacing(10)
        self.chunk_lines = self._spin(1, 1000, 20)
        self.clip_wait = self._dspin(0.1, 10.0, 0.5, 0.1, " s")
        self.chunk_pause = self._dspin(0.0, 30.0, 0.8, 0.1, " s")
        self.eol_combo = QComboBox()
        for label, _ in LINE_ENDINGS:
            self.eol_combo.addItem(label)
        if IS_WIN:
            self.eol_combo.setCurrentIndex(2)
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

        tw = QWidget()
        tg = QGridLayout(tw)
        tg.setContentsMargins(0, 4, 0, 0)
        tg.setHorizontalSpacing(12)
        tg.setVerticalSpacing(10)
        self.char_delay = self._spin(0, 2000, 20, " ms")
        self.hold = self._spin(0, 500, 5, " ms")
        self.newline_extra = self._spin(0, 5000, 80, " ms", step=10)
        self.tabs_spaces = QCheckBox("Tabs → spaces")
        self.tabs_spaces.setChecked(True)
        self.strip_indent = QCheckBox("Remove indentation (editor auto-indents)")
        self.key_method = QComboBox()
        self.key_method.addItem("Scan codes (recommended)", "scancode")
        self.key_method.addItem("Unicode", "unicode")
        self.key_method.currentIndexChanged.connect(
            lambda: self.b.set_method(self.key_method.currentData()))
        tg.addWidget(QLabel("Delay between keys"), 0, 0)
        tg.addWidget(self.char_delay, 0, 1)
        tg.addWidget(QLabel("Key hold time"), 0, 2)
        tg.addWidget(self.hold, 0, 3)
        tg.addWidget(QLabel("Extra pause after Enter"), 1, 0)
        tg.addWidget(self.newline_extra, 1, 1)
        tg.addWidget(self.tabs_spaces, 1, 2, 1, 2)
        tg.addWidget(self.strip_indent, 2, 0, 1, 2)
        if IS_WIN:
            tg.addWidget(QLabel("Keys sent as"), 2, 2)
            tg.addWidget(self.key_method, 2, 3)
        self.strip_warn = QLabel(
            "This looks like Python. Without its indentation, Python code can run without an "
            "error and still do something different. Safer: \"Fix editor auto-indent\" in the "
            "Exact typing tab.")
        self.strip_warn.setObjectName("warn")
        self.strip_warn.setWordWrap(True)
        self.strip_warn.setVisible(False)
        tg.addWidget(self.strip_warn, 3, 0, 1, 5)
        tg.setColumnStretch(4, 1)
        self.stack.addWidget(tw)
        ml.addWidget(self.stack)
        ml.addStretch()
        return mcard

    def _build_options_card(self):
        ocard, ol = card()
        ol.addWidget(section("Options"))
        self.tabs = tabs = QTabWidget()
        tabs.setDocumentMode(True)

        run = QWidget()
        rl = QVBoxLayout(run)
        rl.setContentsMargins(2, 8, 2, 0)
        rl.setSpacing(8)
        drow = QHBoxLayout()
        drow.addWidget(QLabel("Start after"))
        self.countdown = self._spin(1, 120, 5, " s")
        drow.addWidget(self.countdown)
        drow.addStretch()
        rl.addLayout(drow)
        self.shift_enter = QCheckBox("Press Shift+Enter at the end (run cell)")
        self.shift_enter.setChecked(IS_MAC)
        self.smart_quotes = QCheckBox("Replace curly quotes and dashes")
        self.smart_quotes.setChecked(True)
        self.pause_focus = QCheckBox("Pause if I switch to another window")
        self.pause_focus.setChecked(True)
        self.on_top = QCheckBox("Keep this window on top")
        self.on_top.setChecked(True)
        self.on_top.toggled.connect(self.apply_on_top)
        self.beep = QCheckBox("Beep during the countdown")
        self.beep.setChecked(True)
        for cb in (self.shift_enter, self.smart_quotes, self.pause_focus, self.on_top, self.beep):
            rl.addWidget(cb)
        rl.addStretch()
        tabs.addTab(run, "Run")

        blk = QWidget()
        bl = QVBoxLayout(blk)
        bl.setContentsMargins(2, 8, 2, 0)
        bl.setSpacing(8)
        bl.addWidget(QLabel("Split the code into blocks"))
        self.split_combo = QComboBox()
        for label, _ in SPLITS:
            self.split_combo.addItem(label)
        self.split_combo.currentIndexChanged.connect(self.on_split_changed)
        bl.addWidget(self.split_combo)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Pause between blocks"))
        self.block_pause = self._dspin(0.0, 60.0, 1.0, 0.5, " s")
        prow.addWidget(self.block_pause)
        prow.addStretch()
        bl.addLayout(prow)
        self.step_mode = QCheckBox("Send one block per Start (step by step)")
        self.enter_each = QCheckBox("Press Shift+Enter after each block")
        bl.addWidget(self.step_mode)
        bl.addWidget(self.enter_each)
        self.split_hint = hint("")
        bl.addWidget(self.split_hint)
        bl.addStretch()
        tabs.addTab(blk, "Blocks")

        ext = QWidget()
        el = QVBoxLayout(ext)
        el.setContentsMargins(2, 8, 2, 0)
        el.setSpacing(8)
        self.hotkey_cb = QCheckBox(f"Start with the shortcut {SHORTCUT_LABEL}")
        self.hotkey_cb.toggled.connect(self.on_hotkey_toggled)
        el.addWidget(self.hotkey_cb)
        el.addWidget(hint("Click in the remote window, then press the shortcut: it starts at once, "
                          "without a countdown. Press it again to pause."))
        trow = QHBoxLayout()
        self.test_btn = QPushButton("Send test line")
        self.test_btn.clicked.connect(self.send_test_line)
        trow.addWidget(self.test_btn)
        trow.addStretch()
        el.addLayout(trow)
        el.addWidget(hint("Sends this line (no Enter). Compare what arrives to check the speed "
                          "and keyboard layout:"))
        tl = QLabel(TEST_LINE)
        tl.setObjectName("testline")
        tl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        tl.setWordWrap(True)
        el.addWidget(tl)
        el.addStretch()
        tabs.addTab(ext, "Shortcut and test")

        # Exact typing: help for "Type key by key" in editors that change what is typed.
        # Everything here is off unless the user turns it on.
        self.exact_page = exa = QWidget()
        xl = QVBoxLayout(exa)
        xl.setContentsMargins(2, 8, 2, 0)
        xl.setSpacing(6)
        self.exact_note = hint("For Type key by key. All of these are off unless you turn them on.")
        xl.addWidget(self.exact_note)
        self.fix_indent = QCheckBox("Fix editor auto-indent (Shift+Home after each Enter)")
        self.fix_indent.setToolTip(
            "Code editors such as JupyterLab, VS Code and RStudio indent a new line by themselves.\n"
            "Shift+Home selects that indentation, so your own indentation replaces it.")
        xl.addWidget(self.fix_indent)
        self.clean_end = QCheckBox("At the end, delete everything after the cursor")
        self.clean_end.setToolTip(
            "Presses Ctrl+Shift+End, then Delete. This removes closing brackets that the editor\n"
            "added by itself. Use it only in an empty file or at the end of a file.")
        xl.addWidget(self.clean_end)
        xl.addWidget(hint("For editors on Windows or Linux remote desktops. Not for a terminal, "
                          "and not when typing into a Mac app."))
        frow = QHBoxLayout()
        frow.setSpacing(8)
        self.to_file = QCheckBox("Type into a file in a Linux terminal:")
        self.to_file.setToolTip(
            "Click in a terminal (at the shell prompt), not in an editor. Remote Typer types\n"
            "cat > file, your code, and then sha256sum file. The terminal does not change\n"
            "what is typed, so the file is an exact copy.")
        self.file_name = QLineEdit()
        self.file_name.setAccessibleName("File name in the terminal")
        self.file_name.setPlaceholderText("code.txt")
        self.file_name.setMaxLength(200)
        frow.addWidget(self.to_file)
        frow.addWidget(self.file_name, 1)
        xl.addLayout(frow)
        self.file_hint = hint("")
        xl.addWidget(self.file_hint)
        self.file_hash = QLabel("")
        self.file_hash.setObjectName("hash")
        self.file_hash.setAccessibleName("Expected SHA-256 of the file")
        self.file_hash.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.file_hash.setWordWrap(True)
        xl.addWidget(self.file_hash)
        xl.addStretch()
        tabs.addTab(exa, "Exact typing")
        ol.addWidget(tabs)
        return ocard

    def _build_action_bar(self):
        bar = QFrame()
        bar.setObjectName("actionbar")
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(20, 12, 20, 10)
        lay.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("primary")
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.setMinimumWidth(190)
        self.start_btn.clicked.connect(lambda: self.start())
        self._icon(self.start_btn, "play", "#FFFFFF", size=14, filled=True)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.clicked.connect(self.stop)
        self.over_btn = QPushButton("Start over")
        self.over_btn.setObjectName("secondary")
        self.over_btn.setToolTip("Forget where it stopped. The next Start sends the code from the beginning.")
        self.over_btn.clicked.connect(self.start_over)
        self._icon(self.over_btn, "rotate-ccw", size=14)
        row.addWidget(self.start_btn)
        row.addWidget(self.stop_btn)
        row.addWidget(self.over_btn)
        row.addSpacing(6)
        self.status_icon = QLabel()
        self.status_icon.setFixedSize(18, 18)
        row.addWidget(self.status_icon, 0, Qt.AlignVCenter)
        self.status = QLabel(self.IDLE_EMPTY)
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Status")
        row.addWidget(self.status, 1)
        lay.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setAccessibleName("Progress")
        keep = self.progress.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.progress.setSizePolicy(keep)
        lay.addWidget(self.progress)
        foot = QHBoxLayout()
        f1 = QLabel("Stop anytime: press Esc, or move the pointer to the top-left corner of the screen.")
        f1.setObjectName("footer")
        f1.setWordWrap(True)
        f2 = QLabel(f"Version {APP_VERSION}")
        f2.setObjectName("footer")
        foot.addWidget(f1, 1)
        foot.addWidget(f2, 0, Qt.AlignRight | Qt.AlignBottom)
        lay.addLayout(foot)
        return bar

    def side_by_side_width(self):
        """Window width needed to show the Method and Options panels next to each other."""
        m = self.content.layout().contentsMargins()
        return (self.method_card.minimumSizeHint().width() + self.options_card.minimumSizeHint().width()
                + self.settings_row.spacing() + m.left() + m.right()
                + self.scroll.verticalScrollBar().sizeHint().width())

    def default_size(self, fit_screen=True):
        """Opens wide enough for side-by-side panels when the screen allows it."""
        width = max(1020, self.side_by_side_width())
        lay = self.content.layout()
        needed = (lay.heightForWidth(width) if lay.hasHeightForWidth() else lay.minimumSize().height())
        height = max(860, needed + self.action_bar.sizeHint().height() + 4)
        screen = QGuiApplication.primaryScreen() if fit_screen else None
        if screen is not None:
            avail = screen.availableGeometry()
            width, height = min(width, avail.width() - 40), min(height, avail.height() - 40)
        return QSize(width, height)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not hasattr(self, "settings_row"):
            return
        # The panels stack when they would not fit next to each other (this depends on the
        # system font size), so nothing is ever cut off.
        narrow = self.width() < self.side_by_side_width()
        want = QBoxLayout.TopToBottom if narrow else QBoxLayout.LeftToRight
        if self.settings_row.direction() != want:
            self.settings_row.setDirection(want)

    def set_appearance(self, mode):
        self.qs.setValue("appearance", mode)
        self.theme.set_mode(mode)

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
             "newline_extra", "countdown", "block_pause")
    CHECKS = ("restore_clip", "tabs_spaces", "strip_indent", "shift_enter", "smart_quotes",
              "pause_focus", "on_top", "beep", "step_mode", "enter_each",
              "fix_indent", "clean_end", "to_file")
    COMBOS = ("eol_combo", "split_combo", "key_method")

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
        for name in self.COMBOS:
            v = self.qs.value(name)
            if v is not None:
                try:
                    getattr(self, name).setCurrentIndex(int(v))
                except (TypeError, ValueError):
                    pass
        self.file_name.setText(str(self.qs.value("file_name", "") or ""))
        mode = self.qs.value("mode")
        if mode in ("paste", "type"):
            (self.seg_type if mode == "type" else self.seg_paste).setChecked(True)
        self._sync_preset()
        self.apply_on_top(self.on_top.isChecked())
        if str(self.qs.value("hotkey", "false")).lower() in ("true", "1"):
            self.hotkey_cb.setChecked(True)

    def _save_settings(self):
        for name in self.SPINS:
            self.qs.setValue(name, getattr(self, name).value())
        for name in self.CHECKS:
            self.qs.setValue(name, getattr(self, name).isChecked())
        for name in self.COMBOS:
            self.qs.setValue(name, getattr(self, name).currentIndex())
        self.qs.setValue("file_name", self.file_name.text().strip())
        self.qs.setValue("mode", self.mode())
        self.qs.setValue("hotkey", self.hotkey_cb.isChecked())
        if self.loaded_path:
            self.qs.setValue("last_path", self.loaded_path)

    def target_file_name(self):
        """File name for "Type into a file": the field, else the loaded file's name."""
        name = self.file_name.text().strip()
        if not name and self.loaded_path:
            name = os.path.basename(self.loaded_path)
        return name or "code.txt"

    def snapshot(self):
        s = self._snapshot()
        typing = s["mode"] == "type"
        s["to_file"] = typing and self.to_file.isChecked()
        s["file_name"] = self.target_file_name()
        if s["to_file"]:
            # A terminal needs spaces instead of tabs, and nothing that belongs to an editor.
            s.update(tabs_to_spaces=True, strip_indent=False, split="none", shift_enter=False)
        editor = typing and not s["to_file"]
        s["fix_indent"] = editor and self.fix_indent.isChecked() and not s["strip_indent"]
        s["clean_end"] = editor and self.clean_end.isChecked()
        return s

    def _snapshot(self):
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
            "split": SPLITS[self.split_combo.currentIndex()][1],
            "block_pause_s": self.block_pause.value(),
            "step_mode": self.step_mode.isChecked(),
            "enter_each_block": self.enter_each.isChecked(),
        }

    # ---- small helpers ------------------------------------------------------
    def mode(self):
        return "type" if self.seg_type.isChecked() else "paste"

    def apply_on_top(self, on):
        on = bool(on)
        if not self.isVisible():
            self._set_on_top(on)
            return
        # Changing this flag rebuilds the native window, which hides it. On macOS, doing that
        # while the checkbox click is still being handled can leave the window hidden, so
        # wait until the click is finished, then bring the window back.
        QTimer.singleShot(0, lambda: self._set_on_top(on, restore=True))

    def _set_on_top(self, on, restore=False):
        if bool(self.windowFlags() & Qt.WindowStaysOnTopHint) != on:
            geo = self.geometry()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
            if restore:
                self.setGeometry(geo)
        if restore:
            self._bring_back()
        if self._hotkey_on and IS_WIN:
            self._install_hotkey()  # the native window may have been recreated

    def _bring_back(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def _keep_visible(self):
        """Safety net: closing the window quits the app, so a hidden window is never wanted."""
        if self._shown_once and not self._closing and not self.isVisible():
            self._bring_back()

    def showEvent(self, e):
        super().showEvent(e)
        self._shown_once = True

    IDLE_EMPTY = "Load or paste your code, then press Start."
    IDLE_READY = "Ready. Press Start, then click in the remote window before the countdown ends."

    STATUS_ICONS = {"busy": ("circle-play", "accent_text"), "success": ("circle-check", "success"),
                    "paused": ("circle-pause", "warning"), "warning": ("triangle-alert", "warning"),
                    "error": ("triangle-alert", "danger")}

    def set_status(self, msg, kind="info"):
        """Shows a message; kind (info, busy, success, paused, warning, error) sets its colour and icon."""
        self.status.setText(msg)
        if kind != self._status_kind:
            self._status_kind = kind
            self.status.setProperty("kind", kind)
            self.status.style().unpolish(self.status)
            self.status.style().polish(self.status)
            self._paint_status_icon()

    def _paint_status_icon(self):
        spec = self.STATUS_ICONS.get(self._status_kind)
        if spec:
            self.status_icon.setPixmap(svg_icon_pixmap(spec[0], self.theme.tokens[spec[1]], 18))
            self.status_icon.setVisible(True)
        else:
            self.status_icon.clear()
            self.status_icon.setVisible(False)

    def _paint_stop(self):
        active = self.stop_btn.isEnabled()
        if self.stop_btn.property("active") != active:
            self.stop_btn.setProperty("active", active)
            self.stop_btn.style().unpolish(self.stop_btn)
            self.stop_btn.style().polish(self.stop_btn)
        t = self.theme.tokens
        self.stop_btn.setIcon(make_icon("square", "#FFFFFF" if active else t["danger"], None,
                                        t["disabled"], 12, filled=True, gap=6))
        self.stop_btn.setIconSize(QSize(18, 12))

    def _busy(self):
        return self.runner.running or self.count_timer.isActive() or self.wait_timer.isActive()

    def _refresh_start(self):
        """Start is available when not busy and there is code (or a run to resume)."""
        has_code = bool(self.editor.toPlainText().strip())
        has_work = has_code or (
            self.job is not None and not self.job.finished() and not self.job.test)
        self.start_btn.setEnabled(not self._busy() and has_work)
        self.clear_btn.setEnabled(not self._busy() and bool(self.editor.toPlainText()))
        if self.status.text() in (self.IDLE_EMPTY, self.IDLE_READY):
            self.status.setText(self.IDLE_READY if has_code else self.IDLE_EMPTY)
        self.reload_btn.setEnabled(not self._busy() and bool(self.loaded_path))
        active = self._busy() or (self.job is not None and self.job.done > 0
                                  and not self.job.finished() and not self.job.test)
        self.progress.setVisible(active)

    def set_running(self, running):
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.over_btn.setEnabled(not running and self.job is not None)
        self.editor.setReadOnly(running)
        for w in (self.seg_paste, self.seg_type, self.test_btn):
            w.setEnabled(not running)
        if not running and self.job is not None and not self.job.finished() and not self.job.test:
            self.test_btn.setEnabled(False)
            self.test_btn.setToolTip("Finish or press Start over first.")
        else:
            self.test_btn.setToolTip("")
        self._paint_stop()
        if running:
            self.progress.setVisible(True)
        else:
            self._refresh_start()

    def refresh_access(self):
        if not IS_MAC:
            return True
        ok = self.b.trusted(prompt=False)
        self.banner.setVisible(not ok)
        self.chip.setObjectName("chipOk" if ok else "chipWarn")
        self.chip.setText("●  Keyboard access on" if ok else "●  Keyboard access needed")
        self.chip.style().unpolish(self.chip)
        self.chip.style().polish(self.chip)
        return ok

    def ask_access(self):
        self.b.trusted(prompt=True)
        QDesktopServices.openUrl(QUrl(
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"))

    def show_about(self):
        QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<h3>{APP_NAME} {APP_VERSION}</h3>"
            "<p>Sends code to a remote desktop by pasting it in chunks or typing it key by key, "
            "for remote sessions where pasting is slow, unreliable or blocked.</p>"
            f"<p>Developed by {CREATOR}.<br>© {COPYRIGHT_YEAR} {CREATOR}. "
            "Released under the MIT License.</p>")

    # ---- presets ------------------------------------------------------------
    def apply_preset(self, idx):
        values = PRESETS[idx][1]
        if not values:
            return
        self._applying_preset = True
        for w, v in zip((self.chunk_lines, self.clip_wait, self.chunk_pause, self.char_delay,
                         self.hold, self.newline_extra), values):
            w.setValue(v)
        self._applying_preset = False
        self.update_stats()

    def _sync_preset(self):
        """Shows the preset whose values match the current ones, or Custom."""
        current = (self.chunk_lines.value(), round(self.clip_wait.value(), 1),
                   round(self.chunk_pause.value(), 1), self.char_delay.value(),
                   self.hold.value(), self.newline_extra.value())
        idx = 0
        for i, (_, values) in enumerate(PRESETS):
            if values and tuple(values) == current:
                idx = i
                break
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(idx)
        self.preset_combo.blockSignals(False)

    def on_speed_edited(self, *_):
        if not self._applying_preset:
            self._sync_preset()
        self.update_stats()

    # ---- jobs ---------------------------------------------------------------
    def source_text(self):
        cur = self.editor.textCursor()
        if cur.hasSelection():
            # Qt uses U+2029 as the paragraph separator inside selections
            return cur.selectedText().replace(chr(0x2029), "\n"), "the selected lines"
        return self.editor.toPlainText(), "all the code"

    def build_job(self, s, text=None, label=None, test=False):
        if text is None:
            raw, label = self.source_text()
            text = normalise(raw, s["fix_smart_quotes"])
        blocks = split_blocks(text, s["split"])
        if test:
            return Job(s["mode"], [[text]] if s["mode"] == "paste" else [text], s, label, test)
        if s["mode"] == "type" and s.get("to_file"):
            typed, sha = wrap_for_file(prepare_for_typing(text, True, 4, False), s["file_name"])
            job = Job("type", [typed] if text.strip() else [], s, label)
            job.file_sha, job.file_name = sha, s["file_name"]
            return job
        if s["mode"] == "paste":
            payload = [make_chunks(b, s["chunk_lines"], s["eol"]) for b in blocks]
        else:
            payload = []
            for i, b in enumerate(blocks):
                t = prepare_for_typing(b, s["tabs_to_spaces"], 4, s["strip_indent"])
                if s["split"] != "none" and (i < len(blocks) - 1 or text.endswith("\n")):
                    t += "\n"  # the line break that separated this block from the next
                payload.append(t)
        payload = [p for p in payload if p]
        return Job(s["mode"], payload, s, label, test)

    def estimate(self, job):
        s = job.s
        if job.mode == "paste":
            left = job.total - job.done
            secs = left * (s["clip_wait_s"] + 0.25 + s["chunk_pause_s"])
        else:
            rest = "".join([job.blocks[job.bi][job.ui:]] + job.blocks[job.bi + 1:]) \
                if not job.finished() else ""
            secs = (len(rest) * (s["char_delay_ms"] + 2 * s["hold_ms"])
                    + rest.count("\n") * s["newline_ms"]) / 1000.0
        if job.split:
            secs += max(0, job.nblocks - job.bi - 1) * s["block_pause_s"]
        return secs

    def update_stats(self, *_):
        s = self.snapshot()
        if self.job is not None and not self.job.finished() and not self.job.test:
            job, prefix = self.job, "Remaining"
        else:
            job, prefix = self.build_job(s), "Ready"
        text = self.editor.toPlainText()
        n_lines = len(text.splitlines())
        if not text.strip():
            self.stats.setText("No code yet.")
            self._show_file_hash(None)
            self.strip_warn.setVisible(False)
            self._refresh_start()
            return
        left = job.total - job.done
        unit = (f"{left} chunk{'s' if left != 1 else ''}" if job.mode == "paste"
                else f"{left:,} keys")
        if job.split:
            unit = f"{job.nblocks - job.bi} blocks, {unit}"
        lines = f"{n_lines:,} line{'s' if n_lines != 1 else ''}, {len(text):,} characters."
        self.stats.setText(f"{lines}  {prefix}: {unit}, about {fmt_duration(self.estimate(job))}.")
        self._show_file_hash(job)
        self.strip_warn.setVisible(self.strip_indent.isChecked() and self.strip_indent.isEnabled()
                                   and looks_like_python(text, self.loaded_path))
        self._refresh_start()

    def on_mode_changed(self, *_):
        if self.mode() == "paste":
            self.stack.setCurrentIndex(0)
            self.mode_hint.setText(f"Copies a few lines at a time and presses {PASTE_KEYS}. Fast. "
                                   "Use it when the remote computer accepts paste.")
        else:
            self.stack.setCurrentIndex(1)
            self.mode_hint.setText("Presses one key per character, like a person typing. "
                                   "Slower. Use it when paste is blocked.")
        self._sync_exact()
        if self.job is not None and not self.runner.running:
            self.clear_job()
        self.update_stats()

    def on_exact_changed(self, *_):
        self._sync_exact()
        self.update_stats()

    def on_file_target_changed(self, *_):
        """Typing into a file changes what is typed, so a paused run starts again."""
        self._sync_exact()
        if self.job is not None and not self.runner.running:
            self.clear_job()
        self.update_stats()

    def _sync_exact(self):
        """Keeps the Exact typing tab consistent: which options can be used together."""
        typing = self.mode() == "type"
        to_file = self.to_file.isChecked()
        self.to_file.setEnabled(typing)
        self.file_name.setEnabled(typing and to_file)
        for w in (self.fix_indent, self.clean_end):
            w.setEnabled(typing and not to_file)
        if typing and not to_file and self.strip_indent.isChecked():
            self.fix_indent.setEnabled(False)  # one or the other: both would leave no indentation
        self.strip_indent.setEnabled(not to_file)
        if to_file:
            self.file_hint.setText(
                f"Click in the terminal, at the prompt. An existing file named "
                f"{self.target_file_name()} is replaced. Not used here: Remove indentation, "
                "Split, Shift+Enter. When it has finished, the terminal shows a SHA-256. "
                "It must be the same as this one:")
        else:
            self.file_hint.setText("The terminal does not change what is typed, so the file is "
                                   "an exact copy. A SHA-256 check confirms it.")

    def _show_file_hash(self, job):
        sha = job.file_sha if job is not None else None
        # groups of 8, so that the start and the end are easy to compare by eye
        self.file_hash.setText(" ".join(sha[i:i + 8] for i in range(0, 64, 8)) if sha else "")
        self.file_hash.setVisible(bool(sha))

    def on_split_changed(self, *_):
        on = self.split_combo.currentIndex() != 0
        for w in (self.block_pause, self.step_mode, self.enter_each):
            w.setEnabled(on)
        how = SPLITS[self.split_combo.currentIndex()][1]
        self.split_hint.setText({
            "none": "The code is sent in one go.",
            "sas": "Each block ends at a line starting with run; or quit;.",
            "cells": "A new block starts at each line beginning with # %%. "
                     "With Shift+Enter after each block, every cell runs in its own Jupyter cell.",
        }[how])
        if self.job is not None and not self.runner.running:
            self.clear_job()
        self.update_stats()

    # ---- recent files and snippets -------------------------------------------
    def _recent(self):
        try:
            data = json.loads(self.qs.value("recent", "[]", str))
            return [p for p in data if isinstance(p, str)]
        except ValueError:
            return []

    def _add_recent(self, path):
        items = [p for p in self._recent() if p != path]
        self.qs.setValue("recent", json.dumps(([path] + items)[:10]))

    def fill_recent_menu(self):
        m = self.recent_menu
        m.clear()
        items = self._recent()
        if not items:
            a = m.addAction("No recent files")
            a.setEnabled(False)
            return
        for p in items:
            a = m.addAction(f"{os.path.basename(p)}   —   {os.path.dirname(p)}")
            a.triggered.connect(lambda _=False, p=p: self.load_file(p))
        m.addSeparator()
        m.addAction("Clear list").triggered.connect(lambda: self.qs.setValue("recent", "[]"))

    def _snippets(self):
        try:
            data = json.loads(self.qs.value("snippets", "{}", str))
            return {k: v for k, v in data.items() if isinstance(v, str)}
        except ValueError:
            return {}

    def _save_snippets(self, snips):
        self.qs.setValue("snippets", json.dumps(snips))

    def fill_snippet_menu(self):
        m = self.snip_menu
        m.clear()
        snips = self._snippets()
        if snips:
            for name in sorted(snips, key=str.lower):
                m.addAction(name).triggered.connect(lambda _=False, n=name: self.use_snippet(n))
        else:
            a = m.addAction("No snippets yet")
            a.setEnabled(False)
        m.addSeparator()
        m.addAction("Save the code as a snippet…").triggered.connect(self.save_snippet)
        if snips:
            dm = m.addMenu("Delete a snippet")
            for name in sorted(snips, key=str.lower):
                dm.addAction(name).triggered.connect(lambda _=False, n=name: self.delete_snippet(n))

    def use_snippet(self, name):
        text = self._snippets().get(name)
        if text is None or self.runner.running:
            return
        self.editor.setPlainText(text)
        self.loaded_path = self.loaded_text = self.loaded_mtime = None
        self._set_source("snippet", name)
        self.set_status(f"Snippet “{name}” loaded.")

    def save_snippet(self, name=None):
        text, _ = self.source_text()
        if not text.strip():
            self.set_status("There is no code to save as a snippet.")
            return
        if name is None:
            name, ok = QInputDialog.getText(self, "Save snippet", "Name for this snippet:")
            if not ok:
                return
        name = name.strip()
        if not name:
            return
        snips = self._snippets()
        snips[name] = text
        self._save_snippets(snips)
        self.set_status(f"Saved snippet “{name}”.")

    def delete_snippet(self, name):
        snips = self._snippets()
        snips.pop(name, None)
        self._save_snippets(snips)
        self.set_status(f"Deleted snippet “{name}”.")

    # ---- loading -----------------------------------------------------------
    def load_from_field(self):
        p = self.path_edit.text()
        if not p.strip():
            self.set_status("Type or paste a file path first, or use Browse….")
            return
        self.load_file(p)

    def browse(self):
        start = os.path.dirname(self.loaded_path) if self.loaded_path else os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(
            self, "Open a code file", start,
            "Code and text (*.py *.sas *.r *.R *.sql *.txt *.do *.log);;All files (*)")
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
            self.set_status(f"File not found: {path}", "warning")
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
        self._set_source("file", os.path.basename(path))
        self.qs.setValue("last_path", path)
        self._add_recent(path)
        self.set_status(f"Loaded {os.path.basename(path)}.")

    def clear_text(self):
        self.editor.clear()
        self.loaded_path = self.loaded_text = self.loaded_mtime = None
        self._set_source(None, "")
        self._refresh_start()

    def on_text_changed(self):
        if self.runner.running:
            return
        if self.job is not None:
            self.clear_job()
            self.set_status("The code changed, so the next Start sends it from the beginning.", "warning")
        if (self.loaded_text is not None and self.loaded_path
                and self.editor.toPlainText() != self.loaded_text):
            self._set_source("file", f"{os.path.basename(self.loaded_path)} (edited here)")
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
        self.start_btn.setText("Start")
        self.over_btn.setEnabled(False)
        self.test_btn.setEnabled(True)
        self.progress.setValue(0)
        self._refresh_start()

    def _set_source(self, kind, text):
        """Shows where the code came from: a file, a snippet, or nothing."""
        self._source_kind = kind
        self.file_label.setText(text)
        self.file_icon.setVisible(bool(kind))
        if kind:
            name = "file-text" if kind == "file" else "bookmark"
            self.file_icon.setPixmap(svg_icon_pixmap(name, self.theme.tokens["muted"], 16))

    def _prepare(self, test=False):
        """Checks and builds (or reuses) the job. Returns False if it can't start."""
        if not self.refresh_access():
            self.ask_access()
            QMessageBox.information(
                self, APP_NAME,
                "macOS has not allowed Remote Typer to control the keyboard yet.\n\n"
                "In System Settings › Privacy & Security › Accessibility, turn on "
                "Remote Typer. Then quit and reopen it.")
            return False
        s = self.snapshot()
        self.b.set_method(self.key_method.currentData())
        reloaded = False
        if test:
            s.update(split="none", shift_enter=False, to_file=False, fix_indent=False,
                     clean_end=False)
            job = self.build_job(s, text=TEST_LINE, label="the test line", test=True)
            self.job = job
        elif self.job is None or self.job.finished() or self.job.test:
            reloaded = self._refresh_from_disk()
            job = self.build_job(s)
            if job.total == 0:
                self.set_status("There is no code to send.", "warning")
                return False
            if job.mode == "type":
                odd = non_ascii_chars("".join(job.blocks))
                if odd:
                    shown = "  ".join(odd[:15])
                    ans = QMessageBox.question(
                        self, APP_NAME,
                        f"The code has {len(odd)} special character(s) that may not type "
                        f"correctly in a remote session:\n\n{shown}\n\nContinue anyway?")
                    if ans != QMessageBox.Yes:
                        return False
            self.job = job
        else:
            keep = ["mode", "chunk_lines", "eol", "split", "tabs_to_spaces", "strip_indent",
                    "to_file", "file_name"]
            if self.job.file_sha:
                keep.append("shift_enter")  # never Shift+Enter in a terminal
            self.job.s.update({k: v for k, v in s.items() if k not in keep})
        if self.job.mode == "type" and self.b.caps_lock_on():
            QMessageBox.warning(self, APP_NAME, "Caps Lock is on. Turn it off, then press Start again.")
            return False
        self._show_file_hash(self.job)
        self._save_settings()
        self._settings_for_run = s
        self.progress.setMaximum(max(1, self.job.total))
        self.progress.setValue(self.job.done)
        self._reloaded = reloaded
        return True

    def start(self, test=False):
        if self.runner.running or self.count_timer.isActive():
            return
        if not self._prepare(test):
            return
        self.set_running(True)
        self.countdown_left = self._settings_for_run["countdown_s"]
        note = "Loaded the newest version of the file. " if self._reloaded else ""
        self.set_status(note + "Click inside the remote window, where the code should go…", "busy")
        self._tick()
        self.count_timer.start(1000)

    def send_test_line(self):
        self.start(test=True)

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
        key, name = self.b.frontmost()
        if key is None or self.b.is_own(key):
            self.set_running(False)
            self._restore_start_label()
            self.set_status("Not started: Remote Typer was still the active window. Press Start, "
                            "then click in the remote window before the countdown ends.", "warning")
            return
        if self.job.mode == "type" and self.b.caps_lock_on():
            self.set_running(False)
            self._restore_start_label()
            self.set_status("Not started: Caps Lock is on.", "warning")
            return
        self.b.set_target(key)
        verb = "Pasting" if self.job.mode == "paste" else "Typing"
        where = " from where it stopped" if self.job.done else ""
        self.start_btn.setText(f"{verb}…")
        self.set_status(f"{verb} {self.job.label}{where} into {name or 'the active window'}.", "busy")
        self.runner.start(self.job, key)

    def _restore_start_label(self):
        if self.job and not self.job.test and self.job.done:
            self.start_btn.setText("Next block" if self._at_block_start() else "Resume")
        else:
            self.start_btn.setText("Start")
            if self.job and self.job.test:
                self.clear_job()

    def _at_block_start(self):
        return self.job is not None and self.job.split and self.job.ui == 0 and self.job.bi > 0

    def stop(self):
        if self.count_timer.isActive() or self.wait_timer.isActive():
            self.count_timer.stop()
            self.wait_timer.stop()
            self.set_running(False)
            self._restore_start_label()
            if self.job and self.job.done == 0:
                self.clear_job()
            self.set_status("Cancelled.")
            return
        self.runner.stop()

    def start_over(self):
        self.clear_job()
        self.update_stats()
        self.set_status("Reset. The next Start sends the code from the beginning.")

    def on_progress(self, done, total):
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(done)
        if self.job and self.job.mode == "paste":
            blk = f"block {self.job.bi + 1} of {self.job.nblocks}, " if self.job.split else ""
            self.set_status(f"Pasting… {blk}chunk {done} of {total}", "busy")

    def on_done(self, kind, msg):
        job = self.job
        self.set_running(False)
        hk = f" (or {SHORTCUT_LABEL.split(' ')[0]})" if self._hotkey_on else ""
        if job.test:
            if kind == "done":
                self.set_status("Test line sent. Compare it with the line in the Shortcut and test tab.", "success")
            else:
                self.set_status(f"{msg} The test line was not finished.", "paused")
            self.clear_job()
            self.progress.setValue(0)
        elif kind == "done":
            unit = "chunks pasted" if job.mode == "paste" else "keys typed"
            blocks = f" in {job.nblocks} blocks" if job.split else ""
            check = ""
            if job.file_sha:
                check = (f" Now compare the SHA-256 in the terminal with the one in the Exact "
                         f"typing tab (it starts with {job.file_sha[:8]}).")
            self.set_status(f"{msg} {job.total:,} {unit}{blocks}.{check}", "success")
            self.clear_job()
            self.progress.setMaximum(1)
            self.progress.setValue(1)
        elif kind == "block":
            self.set_status(f"{msg} Press Next block{hk} to send block "
                            f"{job.bi + 1}.", "success")
            self.start_btn.setText("Next block")
            self.over_btn.setEnabled(True)
        else:
            self.set_status(f"{msg} Stopped {job.where()}. Press Resume{hk} to continue.",
                            "error" if kind == "error" else "paused")
            self.start_btn.setText("Resume")
            self.over_btn.setEnabled(True)
            if kind == "error":
                QMessageBox.warning(self, APP_NAME, msg)
        self.set_running(False)
        self.update_stats()

    # ---- keyboard shortcut ----------------------------------------------------
    def _install_hotkey(self):
        hwnd = int(self.winId()) if IS_WIN else None
        return self.b.install_hotkey(self.on_hotkey, hwnd)

    def on_hotkey_toggled(self, on):
        if on:
            ok = self._install_hotkey()
            self._hotkey_on = bool(ok)
            if not ok:
                self.hotkey_cb.blockSignals(True)
                self.hotkey_cb.setChecked(False)
                self.hotkey_cb.blockSignals(False)
                why = ("macOS keyboard access is needed first." if IS_MAC
                       else "Another program may already use Ctrl+Alt+P.")
                self.set_status(f"Could not turn on the shortcut. {why}", "warning")
            else:
                self.set_status(f"Shortcut on: click in the remote window, then press {SHORTCUT_LABEL}.")
        else:
            self.b.remove_hotkey()
            self._hotkey_on = False
        self.qs.setValue("hotkey", self._hotkey_on)

    def on_hotkey(self):
        """Shortcut pressed: start at once (no countdown), or pause if already running."""
        if self.runner.running:
            self.runner.stop("Paused with the shortcut.")
            return
        if self.wait_timer.isActive():
            return
        if self.count_timer.isActive():
            self.count_timer.stop()
        elif not self._prepare():
            return
        self.set_running(True)
        self.start_btn.setText("Starting…")
        self.set_status("Release the shortcut keys…", "busy")
        self._wait_started = time.monotonic()
        self.wait_timer.start(50)

    def _wait_for_release(self):
        # The modifier keys of the shortcut must be up before keys are sent.
        if self.b.held_modifier() and time.monotonic() - self._wait_started < 3.0:
            return
        self.wait_timer.stop()
        self._launch()

    def nativeEvent(self, event_type, message):
        if IS_WIN and self._hotkey_on:
            try:
                et = event_type.data() if hasattr(event_type, "data") else bytes(event_type)
                if et == b"windows_generic_MSG":
                    msg = wintypes.MSG.from_address(int(message))
                    if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                        QTimer.singleShot(0, self.on_hotkey)
                        return True, 0
            except Exception:
                pass
        return super().nativeEvent(event_type, message)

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
        self._closing = True
        self.runner.stop()
        self._save_settings()
        self.b.remove_hotkey()
        if hasattr(self.b, "shutdown"):
            self.b.shutdown()
        super().closeEvent(e)


# ---------------------------------------------------------------------------
# Build self-test: proves the packaged app starts and the keyboard/clipboard work
# ---------------------------------------------------------------------------

def run_selftest(app, win, out_path):
    lines = []
    b = win.b
    box = QWidget()
    box.setWindowTitle("Remote Typer self-test")
    lay = QVBoxLayout(box)
    field = QLineEdit()
    lay.addWidget(field)
    area = QPlainTextEdit()  # several lines, for the keys of "Fix editor auto-indent"
    lay.addWidget(area)
    win._selftest_keep = (box, field, area)  # keep the test window alive until the end
    sample = "Hello, World! 123 @#$%"
    on_top_results = []
    to_file = bool(out_path) and out_path != "1"
    finished = []

    def log(s):
        lines.append(s)
        if sys.stdout is not None:  # a windowed Windows app has no console
            try:
                print("selftest:", s, flush=True)
            except Exception:
                pass
        if to_file:
            try:
                with open(out_path, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
            except OSError:
                pass

    def finish():
        if not finished:
            finished.append(True)
            app.quit()

    def guarded(fn):
        def run():
            if finished:
                return
            try:
                fn()
            except Exception as exc:
                log(f"error in {fn.__name__}: {type(exc).__name__}: {exc}")
                finish()
        return run

    def step_clipboard():
        log(f"window opened on {sys.platform}; keyboard access = {b.trusted(False)}")
        t = win.theme.tokens
        log(f"look: {t['scheme']} (appearance setting: {win.theme.mode}); "
            f"system accent = {win.theme.accent}; accent used = {t['accent']}")
        try:
            old = b.get_clipboard()
            ok = b.set_clipboard("remote-typer ✓ 123") and b.get_clipboard() == "remote-typer ✓ 123"
            log(f"clipboard round trip: {'OK' if ok else 'FAILED'}")
            if old is not None:
                b.set_clipboard(old)
        except Exception as exc:
            log(f"clipboard error: {exc}")
        box.show()
        box.raise_()
        box.activateWindow()
        b.activate_self()
        field.setFocus()
        QTimer.singleShot(1500, guarded(step_type))

    def step_type():
        try:
            key, _ = b.frontmost()
            b.set_target(key)
            for ch in sample:
                b.type_char(ch, 0.01)
                app.processEvents()
                time.sleep(0.01)
        except Exception as exc:
            log(f"typing error: {exc}")
        QTimer.singleShot(1000, guarded(step_check_type))

    def step_check_type():
        got = field.text()
        log("typing into a test box: " + ("OK" if got == sample else f"got {got!r}"))
        field.clear()
        b.set_clipboard("PASTE-OK")
        QTimer.singleShot(400, guarded(step_paste))

    def step_paste():
        try:
            b.paste()
        except Exception as exc:
            log(f"paste error: {exc}")
        QTimer.singleShot(1000, guarded(step_check_paste))

    def step_check_paste():
        got = field.text()
        log("paste into a test box: " + ("OK" if got == "PASTE-OK" else f"got {got!r}"))
        on_top_results.append(win.on_top.isChecked())
        win.on_top.setChecked(not win.on_top.isChecked())
        QTimer.singleShot(400, guarded(step_check_on_top))

    def step_check_on_top():
        # checked before the safety net (every second) could hide a problem
        on_top_results.append(win.isVisible() and not win.isMinimized())
        win.on_top.setChecked(on_top_results[0])
        QTimer.singleShot(400, guarded(step_check_on_top_back))

    def step_check_on_top_back():
        back = win.isVisible() and not win.isMinimized()
        ok = on_top_results[1] and back
        log("switching 'keep on top' off and on: " + ("OK, window stays visible" if ok
            else f"window visible after switch = {on_top_results[1]}, after switching back = {back}"))
        # The keys of "Fix editor auto-indent". They are meant for Windows and Linux editors,
        # so a Mac text box may react differently; these lines only report what happened.
        box.raise_()
        box.activateWindow()
        b.activate_self()
        area.setFocus()
        area.setPlainText("abc\n    ")
        area.moveCursor(QTextCursor.End)
        QTimer.singleShot(800, guarded(step_shift_home))

    def step_shift_home():
        try:
            b.select_line_start(0.01)
        except Exception as exc:
            log(f"Shift+Home error: {exc}")
        QTimer.singleShot(600, guarded(step_check_shift_home))

    mac_note = " (Windows and Linux keys; a Mac text box may differ)" if IS_MAC else ""

    def step_check_shift_home():
        got = area.textCursor().selectedText().replace(chr(0x2029), "\n")
        log("Shift+Home selects the indentation of the line: "
            + ("OK" if got == "    " else f"selected {got!r}{mac_note}"))
        area.setPlainText("abcdef\n)\n}")
        cur = area.textCursor()
        cur.setPosition(3)
        area.setTextCursor(cur)
        QTimer.singleShot(300, guarded(step_delete_to_end))

    def step_delete_to_end():
        try:
            b.delete_to_end(0.01)
        except Exception as exc:
            log(f"Ctrl+Shift+End error: {exc}")
        QTimer.singleShot(600, guarded(step_check_delete_to_end))

    def step_check_delete_to_end():
        got = area.toPlainText()
        log("Ctrl+Shift+End, Delete removes the rest: "
            + ("OK" if got == "abc" else f"got {got!r}{mac_note}"))
        area.setPlainText("abc\n    ")
        area.moveCursor(QTextCursor.End)
        QTimer.singleShot(300, guarded(step_clear_line))

    def step_clear_line():
        try:
            b.clear_line_start(0.01)
        except Exception as exc:
            log(f"Shift+Home, Space, Backspace error: {exc}")
        QTimer.singleShot(600, guarded(step_check_clear_line))

    def step_check_clear_line():
        got = area.toPlainText()
        log("Shift+Home, Space, Backspace empties the line: "
            + ("OK" if got == "abc\n" else f"got {got!r}{mac_note}"))
        log("self-test finished")
        finish()

    def timeout():
        if not finished:
            log("self-test timed out")
            finish()

    QTimer.singleShot(1000, guarded(step_clipboard))
    QTimer.singleShot(60000, timeout)


def main(backend=None):
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG)
    accent = system_accent(app)  # read before Fusion replaces the system palette
    app.setStyle("Fusion")
    theme = ThemeManager(app, accent)
    win = MainWindow(backend or make_backend(), theme)
    win.show()
    selftest = os.environ.get("REMOTE_TYPER_SELFTEST")
    if selftest:
        run_selftest(app, win, selftest)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
