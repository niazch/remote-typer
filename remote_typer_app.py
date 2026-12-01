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

Stop at any time: press Esc, or move the pointer to the top-left corner of the
screen. It also pauses if you switch to another window or hold a modifier key.

On macOS the app must be allowed to control the keyboard:
System Settings > Privacy & Security > Accessibility.
"""

import json
import os
import re
import sys
import time
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSpinBox,
    QStackedWidget, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

APP_NAME = "Remote Typer"
APP_VERSION = "2.1.1"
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
VK_SHIFT, VK_CONTROL, VK_MENU, VK_CAPITAL, VK_ESCAPE = 0x10, 0x11, 0x12, 0x14, 0x1B
VK_LWIN, VK_RWIN = 0x5B, 0x5C
SC_ENTER, SC_TAB, SC_LSHIFT, SC_LCTRL, SC_LALT = 0x1C, 0x0F, 0x2A, 0x1D, 0x38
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

    def _scan(self, sc, up=False):
        self._send(self._ki(sc, KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)))

    def tap_scan(self, sc, mods=(), hold=0.005):
        for m in mods:
            self._scan(m)
            time.sleep(hold)
        self._scan(sc)
        time.sleep(hold)
        self._scan(sc, up=True)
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
            elif self.phase == "block_enter":
                self.b.shift_enter()
                self._next_block()
            elif self.phase == "final_enter":
                self.b.shift_enter()
                self._finish("done", "Finished, and pressed Shift+Enter.")
        except Exception as exc:
            self._finish("error", f"{type(exc).__name__}: {exc}")

    def _block_done(self):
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


def code_font():
    families = set(QFontDatabase.families())
    for name in ("SF Mono", "Menlo", "Cascadia Mono", "Consolas", "DejaVu Sans Mono"):
        if name in families:
            f = QFont(name)
            break
    else:
        f = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    f.setPointSize(13 if IS_MAC else 10)
    return f


class CodeEditor(QPlainTextEdit):
    fileDropped = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("editor")
        self.setAcceptDrops(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setFont(code_font())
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
#root, #scroll { background: #F3F4FA; border: none; }
#card { background: #FFFFFF; border: 1px solid #E4E7F0; border-radius: 14px; }
#title { font-size: 24px; font-weight: 700; color: #111827; }
#subtitle, #hint { color: #6B7280; }
#hint { font-size: 12px; }
#section { font-size: 11px; font-weight: 700; color: #8A90A2; letter-spacing: 1px; }
#logo { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4F46E5, stop:1 #9333EA);
        color: white; border-radius: 14px; font-size: 24px; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #F8F9FC; border: 1px solid #D8DCE8; border-radius: 8px; padding: 5px 8px;
    min-height: 20px; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid #6366F1; background: #FFFFFF; }
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled { color: #A3A8B8; }
#editor { background: #0F172A; color: #E2E8F0; border: 2px solid #0F172A;
          border-radius: 12px; padding: 10px; selection-background-color: #4F46E5; }
#editor[dragging="true"] { border: 2px dashed #A5B4FC; background: #1E1B4B; }
QPushButton, QToolButton { background: #EEF0F6; border: 1px solid #D8DCE8; border-radius: 8px;
              padding: 6px 14px; font-weight: 600; }
QToolButton { padding: 4px 12px; }
QToolButton::menu-indicator { image: none; width: 0; }
QPushButton:hover, QToolButton:hover { background: #E2E5F0; }
QPushButton:disabled { color: #A3A8B8; background: #F3F4F8; }
#flat { background: transparent; border: none; color: #6B7280; font-size: 16px; padding: 2px 6px; }
#flat:hover { color: #4F46E5; }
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
QTabWidget::pane { border: none; top: -1px; }
QTabBar { qproperty-drawBase: 0; }
QTabBar::tab { background: transparent; color: #6B7280; padding: 6px 12px; margin-right: 4px;
               border-radius: 8px; font-weight: 600; }
QTabBar::tab:selected { background: #EEF0FF; color: #4338CA; }
QTabBar::tab:hover { color: #111827; }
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
#testline { font-family: monospace; color: #374151; background: #F8F9FC;
            border: 1px dashed #D8DCE8; border-radius: 6px; padding: 6px; }
QMenu { background: #FFFFFF; border: 1px solid #E4E7F0; padding: 4px; }
QMenu::item { padding: 6px 18px; border-radius: 6px; }
QMenu::item:selected { background: #EEF0FF; color: #4338CA; }
QMenu::item:disabled { color: #A3A8B8; }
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

        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(720, 480)
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        if avail is not None:
            self.resize(min(1020, avail.width() - 40), min(840, avail.height() - 40))
        else:
            self.resize(1020, 840)
        self.setAcceptDrops(True)
        self._build()
        self._load_settings()
        self.refresh_access()
        self.access_timer = QTimer(self)
        self.access_timer.timeout.connect(self.refresh_access)
        if IS_MAC:
            self.access_timer.start(3000)
        self.update_stats()
        last = self.qs.value("last_path", "", str)
        if last and os.path.isfile(last):
            self.load_file(last, quiet=True)

    # ---- layout ------------------------------------------------------------
    def _build(self):
        root = QWidget()
        root.setObjectName("root")
        scroll = QScrollArea()
        scroll.setObjectName("scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(root)
        self.setCentralWidget(scroll)
        self.content = root  # scrolls on small screens instead of squeezing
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
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        titles.addWidget(title)
        sub = QLabel("Sends your code to a remote desktop: pasted in chunks or typed key by key.")
        sub.setObjectName("subtitle")
        titles.addWidget(sub)
        head.addLayout(titles, 1)
        self.chip = QLabel()
        self.chip.setVisible(IS_MAC)
        head.addWidget(self.chip, 0, Qt.AlignTop)
        about = QPushButton("ⓘ")
        about.setObjectName("flat")
        about.setToolTip("About Remote Typer")
        about.setCursor(Qt.PointingHandCursor)
        about.clicked.connect(self.show_about)
        head.addWidget(about, 0, Qt.AlignTop)
        outer.addLayout(head)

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

        # code card
        src, sl = card()
        top = QHBoxLayout()
        top.addWidget(section("Code"))
        top.addStretch()
        self.recent_btn = QToolButton()
        self.recent_btn.setText("Recent ▾")
        self.recent_btn.setPopupMode(QToolButton.InstantPopup)
        self.recent_menu = QMenu(self)
        self.recent_menu.aboutToShow.connect(self.fill_recent_menu)
        self.recent_btn.setMenu(self.recent_menu)
        self.snip_btn = QToolButton()
        self.snip_btn.setText("Snippets ▾")
        self.snip_btn.setPopupMode(QToolButton.InstantPopup)
        self.snip_menu = QMenu(self)
        self.snip_menu.aboutToShow.connect(self.fill_snippet_menu)
        self.snip_btn.setMenu(self.snip_menu)
        top.addWidget(self.recent_btn)
        top.addWidget(self.snip_btn)
        sl.addLayout(top)
        prow = QHBoxLayout()
        self.path_edit = PathEdit()
        example = (r"C:\Users\me\Documents\analysis.sas" if IS_WIN
                   else "~/Downloads/Code & Scripts/paste_material.py")
        self.path_edit.setPlaceholderText(f"File path, e.g. {example}")
        self.path_edit.returnPressed.connect(self.load_from_field)
        self.path_edit.fileDropped.connect(self.load_file)
        prow.addWidget(self.path_edit, 1)
        for text, slot in (("Load", self.load_from_field), ("Browse…", self.browse),
                           ("↻ Reload", self.reload_file)):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            prow.addWidget(btn)
        sl.addLayout(prow)
        self.editor = CodeEditor()
        self.editor.setMinimumHeight(170)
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
        row.addWidget(self._build_method_card(), 3)
        row.addWidget(self._build_options_card(), 2)
        outer.addLayout(row)

        # actions
        arow = QHBoxLayout()
        arow.setSpacing(10)
        self.start_btn = QPushButton("▶  Start")
        self.start_btn.setObjectName("primary")
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.setMinimumWidth(260)
        self.start_btn.clicked.connect(lambda: self.start())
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
        f2 = QLabel(f"Version {APP_VERSION}")
        f2.setObjectName("footer")
        foot.addWidget(f1)
        foot.addStretch()
        foot.addWidget(f2)
        outer.addLayout(foot)

        speed_widgets = (self.chunk_lines, self.clip_wait, self.chunk_pause, self.char_delay,
                         self.hold, self.newline_extra)
        for w in speed_widgets:
            w.valueChanged.connect(self.on_speed_edited)
        for w in (self.block_pause,):
            w.valueChanged.connect(self.update_stats)
        for w in (self.tabs_spaces, self.strip_indent, self.smart_quotes):
            w.toggled.connect(self.update_stats)
        self.on_mode_changed()
        self.on_split_changed()
        self.set_running(False)

    def _build_method_card(self):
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
        pg.setVerticalSpacing(8)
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
        tg.setVerticalSpacing(8)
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
        tg.setColumnStretch(4, 1)
        self.stack.addWidget(tw)
        ml.addWidget(self.stack)
        ml.addStretch()
        return mcard

    def _build_options_card(self):
        ocard, ol = card()
        ol.setContentsMargins(14, 12, 14, 12)
        tabs = QTabWidget()
        tabs.setDocumentMode(True)

        run = QWidget()
        rl = QVBoxLayout(run)
        rl.setContentsMargins(4, 8, 4, 0)
        rl.setSpacing(6)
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
        bl.setContentsMargins(4, 8, 4, 0)
        bl.setSpacing(6)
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
        el.setContentsMargins(4, 8, 4, 0)
        el.setSpacing(6)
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
        tabs.addTab(ext, "Extras")
        ol.addWidget(tabs)
        return ocard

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
              "pause_focus", "on_top", "beep", "step_mode", "enter_each")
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
        mode = self.qs.value("mode")
        if mode in ("paste", "type"):
            (self.seg_type if mode == "type" else self.seg_paste).setChecked(True)
        self.preset_combo.setCurrentIndex(0)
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
        self.qs.setValue("mode", self.mode())
        self.qs.setValue("hotkey", self.hotkey_cb.isChecked())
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
            "split": SPLITS[self.split_combo.currentIndex()][1],
            "block_pause_s": self.block_pause.value(),
            "step_mode": self.step_mode.isChecked(),
            "enter_each_block": self.enter_each.isChecked(),
        }

    # ---- small helpers ------------------------------------------------------
    def mode(self):
        return "type" if self.seg_type.isChecked() else "paste"

    def apply_on_top(self, on):
        self.setWindowFlag(Qt.WindowStaysOnTopHint, bool(on))
        if self.isVisible():
            self.show()
        if self._hotkey_on and IS_WIN:
            self._install_hotkey()  # the native window may have been recreated

    def set_status(self, msg):
        self.status.setText(msg)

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

    def on_speed_edited(self, *_):
        if not self._applying_preset and self.preset_combo.currentIndex() != 0:
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentIndex(0)
            self.preset_combo.blockSignals(False)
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
        left = job.total - job.done
        unit = (f"{left} chunk{'s' if left != 1 else ''}" if job.mode == "paste"
                else f"{left:,} keys")
        if job.split:
            unit = f"{job.nblocks - job.bi} blocks, {unit}"
        self.stats.setText(f"{n_lines:,} lines · {len(text):,} characters   ·   "
                           f"{prefix}: {unit}, about {fmt_duration(self.estimate(job))}")

    def on_mode_changed(self, *_):
        if self.mode() == "paste":
            self.stack.setCurrentIndex(0)
            self.mode_hint.setText(f"Copies a few lines at a time and presses {PASTE_KEYS}. Fast. "
                                   "Use it when the remote computer accepts paste.")
        else:
            self.stack.setCurrentIndex(1)
            self.mode_hint.setText("Presses one key per character, like a person typing. "
                                   "Slower. Use it when paste is blocked.")
        if self.job is not None and not self.runner.running:
            self.clear_job()
        self.update_stats()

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
        self.file_label.setText(f"✂ {name}")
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
        self._add_recent(path)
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
        if (self.loaded_text is not None and self.loaded_path
                and self.editor.toPlainText() != self.loaded_text):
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
        self.test_btn.setEnabled(True)
        self.progress.setValue(0)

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
            s.update(split="none", shift_enter=False)
            job = self.build_job(s, text=TEST_LINE, label="the test line", test=True)
            self.job = job
        elif self.job is None or self.job.finished() or self.job.test:
            reloaded = self._refresh_from_disk()
            job = self.build_job(s)
            if job.total == 0:
                self.set_status("There is no code to send.")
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
            keep = ("mode", "chunk_lines", "eol", "split", "tabs_to_spaces", "strip_indent")
            self.job.s.update({k: v for k, v in s.items() if k not in keep})
        if self.job.mode == "type" and self.b.caps_lock_on():
            QMessageBox.warning(self, APP_NAME, "Caps Lock is on. Turn it off, then press Start again.")
            return False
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
        self.set_status(note + "Click inside the remote window, where the code should go…")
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
                            "then click in the remote window before the countdown ends.")
            return
        if self.job.mode == "type" and self.b.caps_lock_on():
            self.set_running(False)
            self._restore_start_label()
            self.set_status("Not started: Caps Lock is on.")
            return
        self.b.set_target(key)
        verb = "Pasting" if self.job.mode == "paste" else "Typing"
        where = " from where it stopped" if self.job.done else ""
        self.start_btn.setText(f"{verb}…")
        self.set_status(f"{verb} {self.job.label}{where} into {name or 'the active window'}.")
        self.runner.start(self.job, key)

    def _restore_start_label(self):
        if self.job and not self.job.test and self.job.done:
            self.start_btn.setText("▶  Next block" if self._at_block_start() else "▶  Resume")
        else:
            self.start_btn.setText("▶  Start")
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
        self.set_status("Reset. The next Start begins from the start.")

    def on_progress(self, done, total):
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(done)
        if self.job and self.job.mode == "paste":
            blk = f"block {self.job.bi + 1} of {self.job.nblocks}, " if self.job.split else ""
            self.set_status(f"Pasting… {blk}chunk {done} of {total}")

    def on_done(self, kind, msg):
        job = self.job
        self.set_running(False)
        hk = f" (or {SHORTCUT_LABEL.split(' ')[0]})" if self._hotkey_on else ""
        if job.test:
            if kind == "done":
                self.set_status("✅  Test line sent. Compare it with the line in the Extras tab.")
            else:
                self.set_status(f"⏸  {msg} The test line was not finished.")
            self.clear_job()
            self.progress.setValue(0)
        elif kind == "done":
            unit = "chunks pasted" if job.mode == "paste" else "keys typed"
            blocks = f" in {job.nblocks} blocks" if job.split else ""
            self.set_status(f"✅  {msg} {job.total:,} {unit}{blocks}.")
            self.clear_job()
            self.progress.setMaximum(1)
            self.progress.setValue(1)
        elif kind == "block":
            self.set_status(f"✅  {msg} Press Next block{hk} to send block "
                            f"{job.bi + 1}.")
            self.start_btn.setText("▶  Next block")
            self.over_btn.setEnabled(True)
        else:
            icon = "⚠️" if kind == "error" else "⏸"
            self.set_status(f"{icon}  {msg} Stopped {job.where()}. Press Resume{hk} to continue.")
            self.start_btn.setText("▶  Resume")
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
                self.set_status(f"Could not turn on the shortcut. {why}")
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
        self.set_status("Release the shortcut keys…")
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
    win._selftest_keep = (box, field)  # keep the test window alive until the end
    sample = "Hello, World! 123 @#$%"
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
    app.setStyle("Fusion")
    arrows = arrow_images()
    app.setStyleSheet(STYLE.replace("@UP@", arrows["up"]).replace("@DOWN@", arrows["down"]))
    win = MainWindow(backend or make_backend())
    win.show()
    selftest = os.environ.get("REMOTE_TYPER_SELFTEST")
    if selftest:
        run_selftest(app, win, selftest)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
