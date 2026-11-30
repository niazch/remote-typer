"""
Remote Typer
============
Types text (for example SAS code) into whichever window has focus, one key at a
time, as if it were typed on the keyboard. Made for remote desktops where
clipboard paste is disabled.

Windows only. Uses only the Python standard library (tkinter + ctypes).

Safety stops while typing:
  * press Esc, or move the mouse to the top-left corner of the screen -> stop
  * the active window changes, or Ctrl/Alt/Shift/Win is held -> pause
A paused or stopped job can be resumed from the exact character it reached.
"""

import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from tkinter import filedialog, messagebox, ttk

APP_NAME = "Remote Typer"
APP_VERSION = "1.0"
IS_WINDOWS = sys.platform == "win32"

CONFIG_PATH = os.path.join(
    os.environ.get("APPDATA", os.path.expanduser("~")), "RemoteTyper", "settings.json"
)

DEFAULTS = {
    "countdown_s": 5,
    "char_delay_ms": 20,
    "hold_ms": 5,
    "newline_delay_ms": 80,
    "mode": "scancode",  # "scancode" (best for RDP/Citrix/VMware) or "unicode"
    "tabs_to_spaces": True,
    "tab_width": 4,
    "fix_smart_quotes": True,
    "strip_indent": False,
    "pause_on_focus_change": True,
    "always_on_top": True,
    "beep": True,
    "font_size": 11,
}

# --------------------------------------------------------------------------
# Text preparation (pure Python, testable on any OS)
# --------------------------------------------------------------------------

REPLACEMENTS = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "″": '"',
    "–": "-", "—": "-", "−": "-", "‐": "-", "‑": "-",
    " ": " ", " ": " ", " ": " ", " ": " ",
    "…": "...",
    "﻿": "", "​": "", "‌": "", "‍": "",
}


def prepare_text(raw, tabs_to_spaces=True, tab_width=4, fix_smart_quotes=True,
                 strip_indent=False):
    """Normalise line endings and optional clean-ups. Returns the text to type."""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    if fix_smart_quotes:
        for bad, good in REPLACEMENTS.items():
            text = text.replace(bad, good)
    lines = []
    for line in text.split("\n"):
        if tabs_to_spaces:
            line = line.expandtabs(tab_width)
        if strip_indent:
            line = line.lstrip(" \t")
        lines.append(line)
    return "\n".join(lines)


def non_ascii_chars(text):
    """Characters outside plain printable ASCII (may not type correctly remotely)."""
    return sorted({c for c in text if c not in "\n\t" and not (32 <= ord(c) < 127)})


def estimate_seconds(text, char_delay_ms, hold_ms, newline_delay_ms):
    n = len(text)
    nl = text.count("\n")
    return (n * (char_delay_ms + hold_ms) + nl * newline_delay_ms) / 1000.0


def fmt_duration(sec):
    sec = int(round(sec))
    if sec < 60:
        return f"{sec} s"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m} min {s:02d} s"
    h, m = divmod(m, 60)
    return f"{h} h {m:02d} min"


def line_col(text, pos):
    line = text.count("\n", 0, pos) + 1
    col = pos - (text.rfind("\n", 0, pos) + 1) + 1
    return line, col


# --------------------------------------------------------------------------
# Windows keyboard injection (SendInput)
# --------------------------------------------------------------------------

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008
MAPVK_VK_TO_VSC = 0

VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_CAPITAL, VK_ESCAPE = 0x14, 0x1B
VK_LWIN, VK_RWIN = 0x5B, 0x5C

SC_ENTER, SC_TAB = 0x1C, 0x0F
SC_LSHIFT, SC_LCTRL, SC_LALT = 0x2A, 0x1D, 0x38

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


if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    winmm = ctypes.WinDLL("winmm")

    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT
    user32.VkKeyScanExW.argtypes = (wintypes.WCHAR, wintypes.HKL)
    user32.VkKeyScanExW.restype = ctypes.c_short
    user32.MapVirtualKeyExW.argtypes = (wintypes.UINT, wintypes.UINT, wintypes.HKL)
    user32.MapVirtualKeyExW.restype = wintypes.UINT
    user32.GetForegroundWindow.argtypes = ()
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetKeyboardLayout.argtypes = (wintypes.DWORD,)
    user32.GetKeyboardLayout.restype = wintypes.HKL
    user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetKeyState.argtypes = (ctypes.c_int,)
    user32.GetKeyState.restype = ctypes.c_short
    user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.MessageBeep.argtypes = (wintypes.UINT,)
    winmm.timeBeginPeriod.argtypes = (wintypes.UINT,)
    winmm.timeEndPeriod.argtypes = (wintypes.UINT,)


def foreground_window():
    return user32.GetForegroundWindow()


def window_thread_and_pid(hwnd):
    pid = wintypes.DWORD(0)
    tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return tid, pid.value


def window_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value or "(untitled window)"


def key_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def caps_lock_on():
    return bool(user32.GetKeyState(VK_CAPITAL) & 1)


def mouse_in_top_left_corner():
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return -3 <= pt.x <= 3 and -3 <= pt.y <= 3


def modifier_held():
    for vk, name in ((VK_CONTROL, "Ctrl"), (VK_MENU, "Alt"), (VK_SHIFT, "Shift"),
                     (VK_LWIN, "Windows"), (VK_RWIN, "Windows")):
        if key_down(vk):
            return name
    return None


class Keyboard:
    """Sends keystrokes with SendInput, either as scan codes or Unicode packets."""

    def __init__(self, mode, hold_s, hkl):
        self.mode = mode
        self.hold_s = hold_s
        self.hkl = hkl

    @staticmethod
    def _ki(scan, flags):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.ki = KEYBDINPUT(0, scan, flags, 0, 0)
        return inp

    @staticmethod
    def _send(inp):
        arr = (INPUT * 1)(inp)
        if user32.SendInput(1, arr, ctypes.sizeof(INPUT)) != 1:
            raise OSError(
                "Windows blocked the keystroke (SendInput failed, error "
                f"{ctypes.get_last_error()}). If the target program runs as "
                "administrator, Remote Typer must also run as administrator."
            )

    def _hold(self):
        if self.hold_s > 0:
            time.sleep(self.hold_s)

    def _scan(self, sc, up=False):
        self._send(self._ki(sc, KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0)))

    def tap_scan(self, sc, mods=()):
        for m in mods:
            self._scan(m)
            self._hold()
        self._scan(sc)
        self._hold()
        self._scan(sc, up=True)
        for m in reversed(mods):
            self._hold()
            self._scan(m, up=True)

    def tap_unicode(self, ch):
        code = ord(ch)
        if code > 0xFFFF:  # outside the BMP: send as a surrogate pair
            code -= 0x10000
            units = (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF))
        else:
            units = (code,)
        for u in units:
            self._send(self._ki(u, KEYEVENTF_UNICODE))
            self._hold()
            self._send(self._ki(u, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))

    def release_modifiers(self):
        for sc in (SC_LSHIFT, SC_LCTRL, SC_LALT):
            try:
                self._scan(sc, up=True)
            except OSError:
                pass

    def type_char(self, ch):
        if ch == "\n":
            self.tap_scan(SC_ENTER)
            return
        if ch == "\t":
            self.tap_scan(SC_TAB)
            return
        if self.mode == "scancode":
            res = user32.VkKeyScanExW(ch, self.hkl)
            if res != -1:
                vk = res & 0xFF
                state = (res >> 8) & 0xFF
                sc = user32.MapVirtualKeyExW(vk, MAPVK_VK_TO_VSC, self.hkl)
                if sc:
                    mods = []
                    if state & 2:
                        mods.append(SC_LCTRL)
                    if state & 4:
                        mods.append(SC_LALT)  # Ctrl+Alt = AltGr on some layouts
                    if state & 1:
                        mods.append(SC_LSHIFT)
                    self.tap_scan(sc, mods)
                    return
            # Character not on the keyboard layout: fall back to Unicode.
        self.tap_unicode(ch)


# --------------------------------------------------------------------------
# Typing worker thread
# --------------------------------------------------------------------------

class TypingWorker(threading.Thread):
    def __init__(self, text, start_pos, settings, target_hwnd, hkl, out_q):
        super().__init__(daemon=True)
        self.text = text
        self.pos = start_pos
        self.s = settings
        self.target = target_hwnd
        self.kb = Keyboard(settings["mode"], settings["hold_ms"] / 1000.0, hkl)
        self.q = out_q
        self.stop_event = threading.Event()

    def run(self):
        char_delay = self.s["char_delay_ms"] / 1000.0
        nl_delay = self.s["newline_delay_ms"] / 1000.0
        winmm.timeBeginPeriod(1)  # 1 ms timer resolution for accurate delays
        try:
            while self.pos < len(self.text):
                if self.stop_event.is_set():
                    self.q.put(("stopped", self.pos, "Stopped."))
                    return
                if key_down(VK_ESCAPE):
                    self.q.put(("stopped", self.pos, "Stopped (Esc pressed)."))
                    return
                if mouse_in_top_left_corner():
                    self.q.put(("stopped", self.pos, "Stopped (mouse in top-left corner)."))
                    return
                held = modifier_held()
                if held:
                    self.q.put(("paused", self.pos, f"Paused: the {held} key is held down."))
                    return
                if self.s["pause_on_focus_change"] and foreground_window() != self.target:
                    self.q.put(("paused", self.pos, "Paused: the active window changed."))
                    return

                ch = self.text[self.pos]
                self.kb.type_char(ch)
                self.pos += 1
                if ch == "\n" or self.pos % 10 == 0:
                    self.q.put(("progress", self.pos, None))
                time.sleep(char_delay + (nl_delay if ch == "\n" else 0))
            self.q.put(("done", self.pos, "Finished typing."))
        except Exception as exc:  # report any failure to the GUI
            self.q.put(("error", self.pos, str(exc)))
        finally:
            self.kb.release_modifiers()
            winmm.timeEndPeriod(1)


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------

def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        for k in s:
            if k in saved and isinstance(saved[k], type(s[k])):
                s[k] = saved[k]
    except (OSError, ValueError):
        pass
    return s


def save_settings(s):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
    except OSError:
        pass


def read_code_file(path):
    with open(path, "rb") as f:
        data = f.read()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = load_settings()
        self.q = queue.Queue()
        self.worker = None
        self.job_text = None      # prepared text of the current/paused job
        self.job_pos = 0          # characters already typed
        self.job_label = ""
        self.countdown_left = 0
        self.countdown_id = None
        self._ignore_modified = False

        root.title(f"{APP_NAME} {APP_VERSION}")
        root.geometry("820x640")
        root.minsize(640, 480)
        root.attributes("-topmost", self.cfg["always_on_top"])
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._build_ui()
        self._poll_queue()
        self.update_estimate()

    # ---- layout -----------------------------------------------------------
    def _build_ui(self):
        root = self.root
        pad = {"padx": 6, "pady": 3}

        bar = ttk.Frame(root)
        bar.pack(fill="x", **pad)
        ttk.Button(bar, text="Open file…", command=self.open_file).pack(side="left")
        ttk.Button(bar, text="Paste from clipboard", command=self.paste_clipboard).pack(side="left", padx=4)
        ttk.Button(bar, text="Clear", command=self.clear_text).pack(side="left")
        ttk.Button(bar, text="A+", width=3, command=lambda: self.zoom(1)).pack(side="right")
        ttk.Button(bar, text="A−", width=3, command=lambda: self.zoom(-1)).pack(side="right", padx=2)
        self.file_label = ttk.Label(bar, text="", foreground="#555")
        self.file_label.pack(side="left", padx=8)

        txt_frame = ttk.Frame(root)
        txt_frame.pack(fill="both", expand=True, **pad)
        self.text = tk.Text(txt_frame, wrap="none", undo=True, height=8, width=60,
                            font=("Consolas", self.cfg["font_size"]))
        ys = ttk.Scrollbar(txt_frame, orient="vertical", command=self.text.yview)
        xs = ttk.Scrollbar(txt_frame, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        txt_frame.rowconfigure(0, weight=1)
        txt_frame.columnconfigure(0, weight=1)
        self.text.bind("<<Modified>>", self.on_text_modified)
        self.text.tag_configure("typed", background="#dff0d8")

        opts = ttk.LabelFrame(root, text="Settings")
        opts.pack(fill="x", **pad)

        self.v = {}
        for key in ("countdown_s", "char_delay_ms", "hold_ms", "newline_delay_ms", "tab_width"):
            self.v[key] = tk.StringVar(value=str(self.cfg[key]))
        for key in ("tabs_to_spaces", "fix_smart_quotes", "strip_indent",
                    "pause_on_focus_change", "always_on_top", "beep"):
            self.v[key] = tk.BooleanVar(value=self.cfg[key])
        self.v["mode"] = tk.StringVar(value=self.cfg["mode"])

        def spin(row, col, label, key, lo, hi, inc=1):
            ttk.Label(opts, text=label).grid(row=row, column=col, sticky="w", padx=6, pady=2)
            sb = ttk.Spinbox(opts, from_=lo, to=hi, increment=inc, width=7,
                             textvariable=self.v[key], command=self.update_estimate)
            sb.grid(row=row, column=col + 1, sticky="w", padx=(0, 16))
            sb.bind("<KeyRelease>", lambda e: self.update_estimate())

        spin(0, 0, "Start after (seconds):", "countdown_s", 1, 120)
        spin(0, 2, "Delay between keys (ms):", "char_delay_ms", 0, 2000)
        spin(1, 0, "Key hold time (ms):", "hold_ms", 0, 500)
        spin(1, 2, "Extra delay after Enter (ms):", "newline_delay_ms", 0, 5000, 10)

        mode = ttk.Frame(opts)
        mode.grid(row=2, column=0, columnspan=4, sticky="w", padx=6, pady=2)
        ttk.Label(mode, text="Typing method:").pack(side="left")
        ttk.Radiobutton(mode, text="Scan codes (best for Remote Desktop / Citrix / VMware)",
                        variable=self.v["mode"], value="scancode").pack(side="left", padx=4)
        ttk.Radiobutton(mode, text="Unicode", variable=self.v["mode"],
                        value="unicode").pack(side="left", padx=4)

        checks = ttk.Frame(opts)
        checks.grid(row=3, column=0, columnspan=4, sticky="w", padx=6, pady=2)
        c1 = ttk.Frame(checks); c1.pack(side="left", anchor="n")
        c2 = ttk.Frame(checks); c2.pack(side="left", anchor="n", padx=20)
        tabrow = ttk.Frame(c1); tabrow.pack(anchor="w")
        ttk.Checkbutton(tabrow, text="Convert tabs to spaces, width", variable=self.v["tabs_to_spaces"],
                        command=self.update_estimate).pack(side="left")
        ttk.Spinbox(tabrow, from_=1, to=16, width=3, textvariable=self.v["tab_width"],
                    command=self.update_estimate).pack(side="left", padx=4)
        ttk.Checkbutton(c1, text="Replace curly quotes and dashes with plain ones",
                        variable=self.v["fix_smart_quotes"], command=self.update_estimate).pack(anchor="w")
        ttk.Checkbutton(c1, text="Remove leading indentation (if the editor auto-indents)",
                        variable=self.v["strip_indent"], command=self.update_estimate).pack(anchor="w")
        ttk.Checkbutton(c2, text="Pause if the active window changes",
                        variable=self.v["pause_on_focus_change"]).pack(anchor="w")
        ttk.Checkbutton(c2, text="Keep this window on top", variable=self.v["always_on_top"],
                        command=lambda: self.root.attributes("-topmost", self.v["always_on_top"].get())
                        ).pack(anchor="w")
        ttk.Checkbutton(c2, text="Beep during countdown", variable=self.v["beep"]).pack(anchor="w")

        run = ttk.Frame(root)
        run.pack(fill="x", **pad)
        style = ttk.Style()
        style.configure("Big.TButton", font=("Segoe UI", 11, "bold"), padding=6)
        self.start_btn = ttk.Button(run, text="▶  Start typing", style="Big.TButton", command=self.start)
        self.start_btn.pack(side="left")
        self.restart_btn = ttk.Button(run, text="Start over", command=self.start_over)
        self.restart_btn.pack(side="left", padx=4)
        self.stop_btn = ttk.Button(run, text="■  Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)
        self.countdown_label = ttk.Label(run, text="", font=("Segoe UI", 16, "bold"), foreground="#c0392b")
        self.countdown_label.pack(side="left", padx=12)
        self.estimate_label = ttk.Label(run, text="", foreground="#555")
        self.estimate_label.pack(side="right")

        self.progress = ttk.Progressbar(root, mode="determinate")
        self.progress.pack(fill="x", **pad)
        self.status = ttk.Label(root, text="Paste or load code, then press Start. "
                                "Selected text only? Select it first.", anchor="w")
        self.status.pack(fill="x", **pad)
        ttk.Label(root, text="To stop: press Esc, or move the mouse to the top-left corner "
                  "of the screen. Typing also pauses if you click another window.",
                  foreground="#555", anchor="w").pack(fill="x", padx=6, pady=(0, 6))
        self.restart_btn.configure(state="disabled")

    # ---- helpers ------------------------------------------------------------
    def int_setting(self, key, lo, hi):
        try:
            val = int(float(self.v[key].get()))
        except (ValueError, tk.TclError):
            val = DEFAULTS[key]
        return max(lo, min(hi, val))

    def snapshot_settings(self):
        s = {
            "countdown_s": self.int_setting("countdown_s", 1, 120),
            "char_delay_ms": self.int_setting("char_delay_ms", 0, 2000),
            "hold_ms": self.int_setting("hold_ms", 0, 500),
            "newline_delay_ms": self.int_setting("newline_delay_ms", 0, 5000),
            "tab_width": self.int_setting("tab_width", 1, 16),
            "mode": self.v["mode"].get(),
            "font_size": self.cfg["font_size"],
        }
        for key in ("tabs_to_spaces", "fix_smart_quotes", "strip_indent",
                    "pause_on_focus_change", "always_on_top", "beep"):
            s[key] = bool(self.v[key].get())
        return s

    def source_text(self):
        """Returns (raw_text, label): the selection if any, else everything."""
        try:
            sel = self.text.get("sel.first", "sel.last")
            if sel:
                return sel, "selection"
        except tk.TclError:
            pass
        return self.text.get("1.0", "end-1c"), "all text"

    def prepared(self, s):
        raw, label = self.source_text()
        return prepare_text(raw, s["tabs_to_spaces"], s["tab_width"],
                            s["fix_smart_quotes"], s["strip_indent"]), label

    def update_estimate(self, *_):
        s = self.snapshot_settings()
        if self.job_text is not None and self.job_pos < len(self.job_text):
            remaining = self.job_text[self.job_pos:]
            prefix = "Remaining"
        else:
            remaining, _ = self.prepared(s)
            prefix = "Length"
        secs = estimate_seconds(remaining, s["char_delay_ms"], s["hold_ms"], s["newline_delay_ms"])
        n_lines = len(remaining.splitlines())
        self.estimate_label.configure(
            text=f"{prefix}: {len(remaining):,} characters, {n_lines:,} lines · about {fmt_duration(secs)}")

    def set_status(self, msg):
        self.status.configure(text=msg)

    def set_running_ui(self, running):
        self.start_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")
        self.restart_btn.configure(state="disabled" if running or self.job_text is None else "normal")
        self.text.configure(state="disabled" if running else "normal")

    def zoom(self, d):
        self.cfg["font_size"] = max(7, min(32, self.cfg["font_size"] + d))
        self.text.configure(font=("Consolas", self.cfg["font_size"]))

    def clear_job(self):
        self.job_text = None
        self.job_pos = 0
        self.start_btn.configure(text="▶  Start typing")
        self.restart_btn.configure(state="disabled")
        self.progress.configure(value=0)

    # ---- text actions ---------------------------------------------------------
    def set_text(self, content):
        self.text.delete("1.0", "end")
        self.text.insert("1.0", content)
        self.text.edit_reset()

    def open_file(self):
        path = filedialog.askopenfilename(
            title="Open code file",
            filetypes=[("SAS and text files", "*.sas *.txt *.r *.R *.py *.sql *.do *.log"),
                       ("All files", "*.*")])
        if not path:
            return
        try:
            self.set_text(read_code_file(path))
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Could not open the file:\n{exc}")
            return
        self.file_label.configure(text=os.path.basename(path))

    def paste_clipboard(self):
        try:
            content = self.root.clipboard_get()
        except tk.TclError:
            messagebox.showinfo(APP_NAME, "The clipboard has no text.")
            return
        self.set_text(content)
        self.file_label.configure(text="(from clipboard)")

    def clear_text(self):
        self.text.delete("1.0", "end")
        self.file_label.configure(text="")

    def on_text_modified(self, _event=None):
        if self.text.edit_modified():
            self.text.edit_modified(False)
            if self.job_text is not None and (self.worker is None or not self.worker.is_alive()):
                self.clear_job()
                self.set_status("Text changed: the next Start begins from the start.")
            self.text.tag_remove("typed", "1.0", "end")
            self.update_estimate()

    # ---- run control --------------------------------------------------------
    def start(self):
        if not IS_WINDOWS:
            messagebox.showerror(APP_NAME, "Remote Typer only works on Windows.")
            return
        s = self.snapshot_settings()
        if self.job_text is None or self.job_pos >= len(self.job_text):
            text, label = self.prepared(s)
            if not text:
                messagebox.showinfo(APP_NAME, "There is no text to type.")
                return
            odd = non_ascii_chars(text)
            if odd:
                shown = " ".join(repr(c) for c in odd[:15])
                if not messagebox.askyesno(
                        APP_NAME,
                        f"The text has {len(odd)} special character(s) that may not type "
                        f"correctly in a remote session:\n\n{shown}\n\nContinue anyway?"):
                    return
            self.job_text, self.job_pos, self.job_label = text, 0, label
            self.progress.configure(maximum=len(text), value=0)
        if s["mode"] == "scancode" and caps_lock_on():
            messagebox.showwarning(APP_NAME, "Caps Lock is on. Turn it off, then press Start again.")
            return
        self.set_running_ui(True)
        self.countdown_left = s["countdown_s"]
        self._settings_for_run = s
        self._tick()

    def _tick(self):
        if self.countdown_left > 0:
            self.countdown_label.configure(text=f"{self.countdown_left}")
            self.set_status("Click inside the remote window where the code should go…")
            if self._settings_for_run["beep"]:
                user32.MessageBeep(0xFFFFFFFF)
            self.countdown_left -= 1
            self.countdown_id = self.root.after(1000, self._tick)
            return
        self.countdown_id = None
        self.countdown_label.configure(text="")
        self._launch()

    def _launch(self):
        s = self._settings_for_run
        hwnd = foreground_window()
        tid, pid = window_thread_and_pid(hwnd)
        if not hwnd or pid == os.getpid():
            self.set_running_ui(False)
            self.set_status("Not started: this window still had focus. Press Start, then "
                            "click inside the remote window before the countdown ends.")
            user32.MessageBeep(0x10)
            return
        if s["mode"] == "scancode" and caps_lock_on():
            self.set_running_ui(False)
            self.set_status("Not started: Caps Lock is on.")
            return
        hkl = user32.GetKeyboardLayout(tid) or user32.GetKeyboardLayout(0)
        line, col = line_col(self.job_text, self.job_pos)
        where = "" if self.job_pos == 0 else f" from line {line}, column {col}"
        self.set_status(f"Typing {self.job_label}{where} into: {window_title(hwnd)}")
        self.worker = TypingWorker(self.job_text, self.job_pos, s, hwnd, hkl, self.q)
        self.worker.start()

    def stop(self):
        if self.countdown_id is not None:
            self.root.after_cancel(self.countdown_id)
            self.countdown_id = None
            self.countdown_label.configure(text="")
            self.set_running_ui(False)
            self.set_status("Countdown cancelled.")
            if self.job_pos == 0:
                self.clear_job()
            return
        if self.worker and self.worker.is_alive():
            self.worker.stop_event.set()

    def start_over(self):
        self.clear_job()
        self.text.tag_remove("typed", "1.0", "end")
        self.update_estimate()
        self.set_status("Reset. The next Start begins from the start.")

    def _mark_typed(self, pos):
        if self.job_label != "all text":
            return
        self.text.tag_remove("typed", "1.0", "end")
        if pos > 0:
            line, col = line_col(self.job_text, pos)
            # Highlight is approximate when tabs/indent options change the text.
            self.text.tag_add("typed", "1.0", f"{line}.{col - 1}")
            self.text.see(f"{line}.{col - 1}")

    def _poll_queue(self):
        try:
            while True:
                kind, pos, msg = self.q.get_nowait()
                self.job_pos = pos
                self.progress.configure(value=pos)
                if kind == "progress":
                    continue
                self.set_running_ui(False)
                self._mark_typed(pos)
                if kind == "done":
                    self.set_status(f"✔ {msg} {len(self.job_text):,} characters typed.")
                    self.clear_job()
                    self.progress.configure(maximum=1, value=1)
                    user32.MessageBeep(0x40)
                else:
                    line, col = line_col(self.job_text, pos)
                    prefix = "Error: " if kind == "error" else ""
                    self.set_status(f"{prefix}{msg} Stopped at line {line}, column {col}. "
                                    "Press Resume to continue from there.")
                    self.start_btn.configure(text="▶  Resume")
                    self.restart_btn.configure(state="normal")
                    if kind == "error":
                        messagebox.showerror(APP_NAME, msg)
                self.update_estimate()
        except queue.Empty:
            pass
        self.root.after(50, self._poll_queue)

    def on_close(self):
        if self.worker and self.worker.is_alive():
            self.worker.stop_event.set()
            self.worker.join(timeout=1.0)
        s = self.snapshot_settings()
        s["font_size"] = self.cfg["font_size"]
        save_settings(s)
        self.root.destroy()


def main():
    if IS_WINDOWS:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on high-DPI screens
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
