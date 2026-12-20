# Remote Typer

Sends code (SAS, Python, …) into a remote desktop window (Citrix, VMware Horizon,
Microsoft Remote Desktop, a browser) when pasting is slow, unreliable or blocked,
and typing by hand is not practical. One app for **Windows** and **Mac (Apple silicon)**.

| Windows | Mac |
|---|---|
| ![Remote Typer on Windows](docs/screenshot-windows.png) | ![Remote Typer on Mac](docs/screenshot-mac.png) |
| ![Remote Typer on Windows, dark appearance](docs/screenshot-windows-dark.png) | ![Remote Typer on Mac, dark appearance](docs/screenshot-mac-dark.png) |

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/how-it-works-dark.svg">
  <img src="docs/how-it-works.svg" width="760" alt="Your code, from a file or pasted text, is loaded into Remote Typer on your computer. Remote Typer pastes it in chunks or types it key by key into the remote window (Citrix, VMware, Remote Desktop or a browser). Nothing is read back from the remote computer. Press Esc, or move the pointer to the top-left corner of the screen, to stop at any time.">
</picture>

## Intended use

Remote Typer is an accessibility aid. It does only what a person could do at the keyboard:
it types characters, or pastes text you could paste yourself, into the window you choose.
It does not read anything from the remote computer, and it does not change or switch off
any setting or security control there.

Some organizations block pasting on purpose. Use Remote Typer only where your organization's
rules allow it, and ask the system administrator if you are not sure.

## Download

Open **Releases** (right side of the repository page) and download the latest version:

- Windows: `RemoteTyper-<version>-windows.exe`
- Mac: `RemoteTyper-<version>-mac.zip`

The release notes explain the one-time steps the first time you open the app on each system.

## How to use

1. **Load the code**: drag a file onto the window, type or paste its path and press
   **Load**, click **Browse…**, pick from **Recent** or **Snippets**, or paste the code
   into the box. Select some lines to send only those. If the loaded file changes on
   disk, **Start** uses the newest version (unless you edited the code in the box).
2. **Choose the method**:
   - **Paste in chunks** copies *N* lines at a time to the clipboard and presses
     Ctrl+V / ⌘V. Fast; for remote sessions that accept paste. Your clipboard is put back afterwards.
   - **Type key by key** presses one key per character. Slower; for sessions where paste is blocked.
3. Press **Start**, then click inside the remote window during the countdown.

**Stop:** press **Esc**, or move the pointer to the **top-left corner** of the screen.
Sending also **pauses** if another window becomes active or a modifier key
(Ctrl, Alt, Shift, Cmd, Option, Windows) is held. **Resume** continues where it
stopped; **Start over** begins again.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/run-states-dark.svg">
  <img src="docs/run-states.svg" width="960" alt="Start begins a countdown; when it ends, the code is sent until it is finished. Stop during the countdown goes back to Start. Stopping or pausing while sending, or sending one block, leads to Waiting: Resume (or Next block) starts the countdown again and continues where it stopped; Start over goes back to the beginning. The optional shortcut starts sending at once, without a countdown. Sending also pauses by itself if another window becomes active or a modifier key is held down.">
</picture>

## Options (all optional)

| Where | Option | What it does |
|---|---|---|
| Header | Appearance | Match system (default), Light or Dark. The accent colour follows the one chosen in the system settings. |
| Method | Speed preset | Careful (slow connections), Standard, or Quick. Values that match none of them show as Custom. |
| Run | Shift+Enter at the end | Runs the Jupyter cell when finished. |
| Blocks | Split the code | Into SAS steps (ending in `run;` or `quit;`) or Jupyter cells (`# %%`). |
| Blocks | One block per Start | Sends one block, then waits for **Next block** (or the shortcut). |
| Blocks | Shift+Enter after each block | Runs each block as it arrives (for example, one Jupyter cell each). |
| Shortcut and test | Start with a shortcut | Ctrl+Alt+P (Windows) / ⌃⌥P (Mac): click in the remote window and press it; no countdown. Press again to pause. |
| Shortcut and test | Send test line | Sends a line with every symbol, to check the keyboard layout and speed. |
| Exact typing | Fix editor auto-indent | For *Type key by key* into a code editor that indents new lines by itself (JupyterLab, VS Code, RStudio). Presses Shift+Home after each Enter, so your own indentation replaces the editor's. For Windows and Linux remote desktops; not for a terminal or a Mac app. |
| Exact typing | Delete everything after the cursor at the end | Presses Ctrl+Shift+End, then Delete. Removes closing brackets that the editor added by itself. Use it only in an empty file or at the end of a file. |
| Exact typing | Type into a file in a Linux terminal | Types `cat > file`, your code, and `sha256sum file` at the shell prompt. A terminal does not change what is typed, so the file is an exact copy. Compare the SHA-256 in the terminal with the one shown in the app. An existing file with that name is replaced. |

The *Exact typing* options are off unless you turn them on.

## Tips and known limits

- **Test first** in a plain text editor on the remote machine.
- **Typing speed.** If characters go missing, increase *Delay between keys* (try 30–50 ms)
  or choose the *Careful* preset.
- **Editor auto-features.** Auto-indent, auto-closing brackets and auto-complete in the
  remote editor can change typed code. Pasting is not affected. For typing there are three ways:
  turn these features off in the editor; use the *Exact typing* options; or type into something
  that changes nothing, such as a terminal (*Type into a file*) or, on Windows, Notepad (save the
  file, then run it, for example with `%include` in SAS). Always compare the first lines with
  your source.
- **Remove indentation and Python.** Without its indentation, Python code can run without an
  error and still do something different. The app warns when it sees Python. Prefer
  *Fix editor auto-indent* for Python.
- **Keyboard layout.** When typing, the local and remote layouts should match (for example
  both "US"); otherwise symbols such as `"`, `@`, `\` may come out wrong. Use *Send test line* to check.
- **Caps Lock** must be off for typing; the app checks this.
- **Shortcut.** Some remote-desktop apps capture every key in full-screen mode, so the shortcut
  may not reach Remote Typer. Use Start with the countdown in that case.
- **Windows: administrator windows.** Windows does not let a normal program type into a program
  that runs as administrator. Run Remote Typer as administrator too.
- **Keyboard only.** Every control can be reached with Tab. Inside the code box, Tab types a
  tab character; press **Ctrl+Tab** to move on to the next control (Shift+Tab goes back).
- **Unsigned apps.** Both programs are unsigned, so Windows SmartScreen and macOS Gatekeeper
  warn the first time (see the release notes). IT may need to approve them on managed computers.

## Making a new release

1. Change `APP_VERSION` in `remote_typer_app.py`.
2. Put the same number in the `VERSION` file and commit to `main`.

The **Build and release** workflow then builds both programs, checks that they start, and
publishes the Release. It can also be started by hand from the Actions tab.

## Files

| File | Purpose |
|---|---|
| `remote_typer_app.py` | The app (Windows and Mac) |
| `make_icon.py` | Draws the app icon |
| `release_tools.py` | Writes the Windows file details (version, copyright) |
| `make_screenshots.py`, `docs/` | Screenshots for this README, light and dark (the *Update screenshots* workflow) |
| `docs/make_diagrams.py` | Draws the two diagrams in this README (`docs/how-it-works*.svg`, `docs/run-states*.svg`) |
| `docs/DESIGN.md` | The look of the app: colours, type, spacing and accessibility rules |
| `THIRD_PARTY_NOTICES.md` | Licence of the icons used in the app (Lucide, ISC) |
| `build_exe.bat` | Builds the Windows program on a local PC |
| `VERSION`, `RELEASE_NOTES.md` | Version number and text of the release |
| `.github/workflows/release.yml` | Builds and publishes the Release |

## License

Released under the [MIT License](LICENSE). © 2026 Niaz Chalabianloo.
